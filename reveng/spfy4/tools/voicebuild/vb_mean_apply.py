#!/usr/bin/env python3
"""Compute this voice's own `mean` chunk and write it into the VIN.

92 half-phone classes x 8 columns, as four (mean, sd) pairs:

    0,1  duration   CONFIRMED. Recomputing Tom's column 0 from Tom's own
                    dur_like reproduces it, with the error collapsing as class
                    size grows (7.1 -> 2.1 ms across size buckets, both
                    voices). The residual is a population difference: his feat
                    lists 8,118 filenames against ~6,849 shipped recordings.
    2,3  pitch      APPROXIMATE. Mean/sd of unit F0 lands within ~5 Hz of
                    Tom's on vowel classes (123.8 vs 118.5 on aa1) and shows
                    the same L>R asymmetry, but consonant classes diverge and
                    the exact treatment of unvoiced units is not pinned.
    4,5  voice      UNVERIFIED definition. Taken as the fraction of the unit's
                    milliseconds that carry an F0, which reproduces the shape
                    Tom shows (vowels ~0.99, obstruents ~0.75).
    6,7  power      UNVERIFIED definition. Taken as ln(RMS); Tom's column sits
                    at 4.8-6.2, which ln(RMS) of 8 kHz speech matches.

⚠ Keeping the TEMPLATE's mean would be strictly worse than an approximate one
of our own: it describes a different speaker entirely, and this chunk exists
to Z-score THIS voice's features.

    python vb_mean_apply.py <voice.vin> <voice8.vdb> --render-dir <dir>
"""
import argparse
import os
import struct
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_prsl as P  # noqa: E402
import vb_mean as M  # noqa: E402
import vb_build1 as B  # noqa: E402
from vb_addrcheck import read_indx  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

N_HP = 92


def feat_filenames(vin_riff):
    """stored_id -> recording name."""
    out = {}
    for key, raw in B.template_feat_sections(vin_riff.get(b"feat")):
        if key != "filename":
            continue
        p = 2 + len(key)
        n = struct.unpack_from("<I", raw, p)[0]
        p += 4
        for _ in range(n):
            nl = struct.unpack_from("<H", raw, p)[0]
            p += 2
            nm = raw[p:p + nl].decode("latin-1")
            p += nl
            sid = struct.unpack_from("<I", raw, p)[0]
            p += 4
            out[sid] = nm
    return out


def chunk_map(vdb_riff, bpms=8):
    """feat name -> (base recording name, its ms offset into that recording).

    ⚠ THE SIDECARS ARE PER RECORDING, THE INDX IS PER CHUNK. `vb_build1`
    splits a recording longer than CHUNK_MS into several indx entries named
    `<stem>~<k>` that all point into one contiguous run of audio, because
    local_pos is a u16 and cannot reach past 65,535 ms. But `.wav` and `.f0`
    exist once per RECORDING, so `rdir / f"{nm}.wav"` misses for every chunk
    after the first -- which is not an error here, it is a silent `continue`.
    It cost 25.2% of this voice's units their audio statistics, and the only
    symptom was the coverage line reading 74.8%.

    The suffix says which base to look for; the OFFSET comes from the indx,
    which is the authority on where a chunk starts. A name that parses like a
    chunk but whose base is not in the indx is left alone.
    """
    idx = read_indx(vdb_riff)
    off = {nm: o for o, nm in idx if nm}
    out = {}
    for _o, nm in idx:
        if not nm or B.CHUNK_SEP not in nm:
            continue
        base, _sep, tail = nm.rpartition(B.CHUNK_SEP)
        if not tail.isdigit() or base not in off:
            continue
        d = off[nm] - off[base]
        if d >= 0:
            out[nm] = (base, d // bpms)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("vin")
    ap.add_argument("--vdb", default=None,
                    help="the matching VDB; defaults to <voice>8.vdb beside "
                         "the VIN. Needed only to resolve chunked recordings "
                         "back to their sidecars.")
    ap.add_argument("--render-dir", default=str(
        REPO / "reveng" / "en-US" / "jillrt" / "output" / "render"))
    a = ap.parse_args()
    from pathlib import Path
    vin_p, rdir = Path(a.vin), Path(a.render_dir)
    vdb_p = Path(a.vdb) if a.vdb else vin_p.with_name(vin_p.stem + "8.vdb")

    r = V.Riff(V.read_encoded(vin_p))
    ver, data = V.unit_version(r)
    lay = V.UNIT_LAYOUT[ver]
    stride, n = lay["size"], len(data) // lay["size"]
    raw = np.frombuffer(data, dtype=np.uint8, count=n * stride).reshape(n, stride)

    l2f = P.labl_to_feat(r)
    lut = np.arange(256, dtype=np.int64)
    for k, v in l2f.items():
        lut[k] = v
    hp = lut[raw[:, lay["pc"]].astype(np.int64)] * 2 + (np.arange(n) & 1)
    fidx = raw[:, 4].astype(np.int64) | (raw[:, 5].astype(np.int64) << 8)
    lp = raw[:, 6].astype(np.int64) | (raw[:, 7].astype(np.int64) << 8)
    dl = raw[:, 0x0A].astype(np.int64) | (raw[:, 0x0B].astype(np.int64) << 8)
    f0b = raw[:, lay["f0"]:lay["f0"] + 3].astype(np.float64)

    names = feat_filenames(r)
    cmap = {}
    if vdb_p.is_file():
        cmap = chunk_map(V.Riff(V.read_encoded(vdb_p)))
    else:
        print(f"  ⚠ no VDB at {vdb_p} -- chunked recordings cannot be "
              f"resolved to their sidecars", file=sys.stderr)
    print(f"{n:,} units over {len(set(fidx.tolist())):,} indx entries"
          + (f" ({len(cmap):,} of them chunks of a longer recording)"
             if cmap else ""))

    # ⚠ pitch here is REAL Hz, not the unit record's quantised byte. Tom's
    # stored f0_mid is 118 +/- 6.3 while his mean chunk reads 123.8 +/- 22.1 --
    # the two chunks are on different scales, and computing this column from
    # the stored bytes gave sd 4.77 where 22.1 was wanted.
    voice = np.zeros(n)
    power = np.zeros(n)
    pitch = np.zeros(n)
    have = np.zeros(n, dtype=bool)
    missing, cached = [], (None, None, None)
    for f in sorted(set(fidx.tolist())):
        nm = names.get(f)
        if not nm:
            continue
        base, off_ms = cmap.get(nm, (nm, 0))
        fp, wp = rdir / f"{base}.f0", rdir / f"{base}.wav"
        if not (fp.is_file() and wp.is_file()):
            missing.append(nm)
            continue
        # Chunks of one recording arrive consecutively and share a sidecar,
        # so a one-deep cache keeps the read count at one per RECORDING.
        if cached[0] != base:
            with wave.open(str(wp)) as w:
                cached = (base,
                          np.frombuffer(fp.read_bytes(), dtype=np.uint8),
                          np.frombuffer(w.readframes(w.getnframes()),
                                        dtype="<i2").astype(np.float64))
        _b, trk, x = cached
        sel = np.flatnonzero(fidx == f)
        for u in sel:
            a0, a1 = lp[u] + off_ms, lp[u] + off_ms + max(1, dl[u])
            seg = trk[a0:a1]
            voice[u] = float((seg > 0).mean()) if seg.size else 0.0
            vv = seg[seg > 0]
            pitch[u] = float(vv.mean()) if vv.size else 0.0
            s0, s1 = a0 * 8, a1 * 8
            xs = x[s0:s1]
            if xs.size:
                power[u] = float(np.log(np.sqrt((xs ** 2).mean()) + 1.0))
            have[u] = True
    print(f"  audio stats for {int(have.sum()):,} units "
          f"({100.0*have.sum()/n:.1f}%)")
    # ⚠ LOUD, because the previous failure was silent: the coverage line alone
    # read 74.8% and nothing said WHY, so a systematic quarter of the voice
    # went missing without a message.
    if missing:
        print(f"  ⚠ {len(missing):,} indx entries had no .wav/.f0 in "
              f"{rdir} -- their units carry NO audio statistics. "
              f"First few: {', '.join(missing[:5])}", file=sys.stderr)

    rows = []
    for c in range(N_HP):
        m = hp == c
        if not m.any():
            rows.append([0.0] * 8)
            continue
        d = dl[m].astype(float)
        d = d[d < 20000]
        pv = pitch[m & have]
        pv = pv[pv > 0]
        vv = voice[m & have]
        pw = power[m & have]

        def ms(arr):
            return (float(arr.mean()), float(arr.std())) if arr.size else (0.0, 0.0)

        dm, ds = ms(d)
        pm, ps = ms(pv)
        vm, vs = ms(vv)
        wm, ws = ms(pw)
        rows.append([dm, ds, pm, ps, vm, vs, wm, ws])

    blob = M.write_mean(rows)
    old = r.get(b"mean")
    if not r.set(b"mean", blob):
        print("no mean chunk", file=sys.stderr)
        return 1
    out = r.to_bytes()
    r.declared = len(out) - 8
    V.write_encoded(vin_p, r.to_bytes())

    live = [x for x in rows if x[0] > 0]
    print(f"  mean chunk {len(old):,} -> {len(blob):,} B, "
          f"{len(live)} populated classes")
    print(f"  {'col':<10s} {'median':>9s}   (tom reference)")
    ref = ["dur 53.1", "dur_z 18.0", "pitch 123.8", "pitch_z 22.1",
           "voice 0.989", "voice_z 0.054", "power 6.23", "power_z 0.17"]
    for i, nm in enumerate(M.COLS):
        med = float(np.median([x[i] for x in live]))
        print(f"  {nm:<10s} {med:9.3f}   {ref[i]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
