#!/usr/bin/env python3
"""What IS the unit record's f0 byte? Regress it against measured F0.

Comparing phrase medians said the field is Hz for Tom (121 measured vs 118
stored, ratio 1.03) and NOT for Jill (186 vs 130, ratio 1.43). That is two
whole-utterance numbers per voice, which cannot distinguish a scale factor
from an offset, a clamp, or a nonlinearity.

This pairs them properly: decode the voice's own VDB, measure F0 at each
unit's midpoint, and regress the stored byte on it -- thousands of points per
voice, from the audio the byte was derived from.

Why it matters: the engine's join-continuity term is a RATIO
(`12*log2(b/a)`), so any consistent per-voice scale cancels there. The
ABSOLUTE term compares against `f0tr` predictions instead, so if we inherit
Tom's tree our bytes must live in Tom's scale -- or we regenerate the tree's
leaves from our own units and any self-consistent scale will do.

    python vb_f0_scale.py --voice tom --voice jill --recordings 500
"""
import argparse
import audioop
import os
import struct
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402
import vb_vin as V  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def feat_filenames(vin):
    """feat['filename'] in id order -- what unit.file_idx actually indexes.

    ⛔⛔ unit.file_idx IS NOT A POSITION IN `indx`. It is an id into
    feat['filename'], and that name is then looked up in the VDB's indx. This
    script used to index `indx` positionally, and the two orders DISAGREE:
    jill matches positionally on 63.89% of entries, tom on 8.43%. So almost
    every unit was regressed against ANOTHER RECORDING'S audio, and the result
    -- "tom's f0 bytes are measured F0, jill's are not" -- was an artefact of
    the pairing, not a property of either voice.
    """
    feat = vin.get(b"feat")
    p = 0
    while p + 2 <= len(feat):
        klen = struct.unpack_from("<H", feat, p)[0]
        p += 2
        key = feat[p:p + klen].decode("latin-1")
        p += klen
        cnt = struct.unpack_from("<I", feat, p)[0]
        p += 4
        vals = []
        for _ in range(cnt):
            nl = struct.unpack_from("<H", feat, p)[0]
            p += 2
            nm = feat[p:p + nl].decode("latin-1")
            p += nl
            vid = struct.unpack_from("<I", feat, p)[0]
            p += 4
            vals.append((vid, nm))
        if key == "filename":
            return [nm for _vid, nm in sorted(vals)]
    return None


def vdb_records(vdb_path):
    """name -> (offset, size) over the u-law data chunk, plus the chunk."""
    raw = V.read_encoded(vdb_path)
    r = V.Riff(raw)
    data = r.get(b"data")
    ix = r.get(b"indx")
    n = struct.unpack_from("<I", ix, 0)[0]
    p = 4
    ents = []
    for _ in range(n):
        off = struct.unpack_from("<I", ix, p)[0]
        p += 4
        nl = struct.unpack_from("<H", ix, p)[0]
        p += 2
        nm = ix[p:p + nl].decode("latin-1")
        p += nl
        ents.append((off, nm))
    return data, ents


def _track(args):
    """F0 per ms for one recording, plus its index."""
    idx, pcm_bytes, lo, hi = args
    import pyworld as pw
    x = np.frombuffer(audioop.ulaw2lin(pcm_bytes, 2),
                      dtype="<i2").astype(np.float64) / 32768.0
    if x.size < 400:
        return idx, None
    f0, _t = pw.harvest(x, 8000, frame_period=1.0, f0_floor=lo, f0_ceil=hi)
    return idx, f0.astype(np.float32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", action="append", default=None)
    ap.add_argument("--recordings", type=int, default=500)
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    ap.add_argument("--field", type=int, default=2, help="0 f0_start, 1 f0_end, 2 f0_mid, 3 f0_context")
    a = ap.parse_args()

    for v in a.voice or ["tom", "jill"]:
        vd = REPO / "en-US" / v
        vin = V.Riff(V.read_encoded(vd / f"{v}.vin"))
        ver, ud = V.unit_version(vin)
        lay = V.UNIT_LAYOUT[ver]
        stride, n = lay["size"], len(ud) // lay["size"]
        raw = np.frombuffer(ud, dtype=np.uint8,
                            count=n * stride).reshape(n, stride)
        fidx = raw[:, 4].astype(np.int64) | (raw[:, 5].astype(np.int64) << 8)
        lp = raw[:, 6].astype(np.int64) | (raw[:, 7].astype(np.int64) << 8)
        dl = raw[:, 0x0A].astype(np.int64) | (raw[:, 0x0B].astype(np.int64) << 8)
        stored = raw[:, lay["f0"] + a.field].astype(np.float64)

        data, ents = vdb_records(vd / f"{v}8.vdb")
        names = feat_filenames(vin)
        if not names:
            print(f"{v}: no feat['filename'], skipping")
            continue
        # name -> (offset, end). rec_size comes from the NEXT indx entry.
        by_name = {}
        for i in range(len(ents) - 1):
            off, nm = ents[i]
            nxt = ents[i + 1][0]
            if nxt > off:
                by_name[nm] = (off, nxt)
        # ⚠ SELF-CHECK, printed every run. If these two orders ever agree
        # completely the positional shortcut would be harmless -- they do not,
        # and this line is what stops the shortcut creeping back in.
        m = min(len(names), len(ents) - 1)
        same = sum(1 for i in range(m) if names[i] == ents[i][1])
        print(f"\n{v}: feat/indx order agrees positionally on "
              f"{same:,}/{m:,} = {100.0*same/max(m,1):.2f}% "
              f"-- resolving file_idx BY NAME")

        # file_idx -> track slot, for the first --recordings feat entries that
        # actually resolve in the VDB.
        jobs = []
        want = {}
        for fi in range(len(names)):
            if len(jobs) >= a.recordings:
                break
            rec = by_name.get(names[fi])
            if rec is None:
                continue
            want[fi] = len(jobs)
            jobs.append((len(jobs), data[rec[0]:rec[1]], 60.0, 400.0))
        tracks = {}
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            for i, f0 in ex.map(_track, jobs):
                if f0 is not None:
                    tracks[i] = f0
        # Re-key from job slot back to file_idx so the pairing below is direct.
        tracks = {fi: tracks[slot] for fi, slot in want.items()
                  if slot in tracks}

        # ⚠ EACH FIELD HAS ITS OWN TIME POINT. Pairing f0_start against the
        # unit's MIDPOINT (which this did for every field) mismatches the
        # measurement by half a phone and reads as "the byte is not F0" when
        # the pairing, not the byte, is what is wrong.
        xs, ys = [], []
        for u in range(n):
            f = int(fidx[u])
            if f not in tracks or stored[u] <= 0:
                continue
            t = tracks[f]
            if a.field == 0:
                at = int(lp[u])
            elif a.field == 1:
                at = int(lp[u] + dl[u])
            else:
                at = int(lp[u] + dl[u] // 2)
            if 0 <= at < t.size and t[at] > 0:
                xs.append(float(t[at]))
                ys.append(stored[u])
        if len(xs) < 200:
            print(f"{v}: only {len(xs)} paired points, skipping")
            continue
        x = np.array(xs)
        y = np.array(ys)
        # Trim octave outliers on the MEASURED side before fitting.
        med = np.median(x)
        keep = (x > med / 1.5) & (x < med * 1.5)
        x, y = x[keep], y[keep]
        A = np.column_stack([x, np.ones_like(x)])
        (m, c), *_ = np.linalg.lstsq(A, y, rcond=None)
        r2 = 1.0 - np.sum((y - (m * x + c)) ** 2) / np.sum((y - y.mean()) ** 2)
        ratio = float(np.median(y / x))
        print(f"\n{v}: {len(x):,} paired units from {len(tracks)} recordings")
        print(f"  measured F0 median {np.median(x):7.2f} Hz   "
              f"stored median {np.median(y):7.2f}")
        print(f"  stored = {m:.4f} * Hz + {c:.3f}   R^2 = {r2:.4f}")
        print(f"  median per-unit ratio stored/Hz = {ratio:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
