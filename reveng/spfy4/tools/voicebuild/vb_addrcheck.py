#!/usr/bin/env python3
"""Do units address the audio they were CUT FROM? The addressing test.

`vb_pickcheck.py` showed selection is right (98.7% of picks carry the phone the
FE asked for), so fluent-but-wrong output has to come from the audio side: the
right unit playing the wrong samples.

Two ways that happens, both checked here:

    OFF-BY-N    unit.file_idx does not name the recording the unit was cut
                from. `vb_build1` writes file_idx = enumerate(stems) but only
                appends to `indx` AFTER a mono/16-bit check that can `continue`
                -- one rejected wav shifts every later unit onto a different
                recording.
    OVERRUN     local_pos + dur_like runs past the end of its own recording,
                so the engine reads on into the NEXT recording's audio. That
                is fluent speech of entirely unrelated words.

The check is exact, not statistical: the VDB holds u-law of the very wav still
on disk in the render dir, so the bytes must be equal. A mismatch also reports
WHICH recording the samples actually came from, which names the shift directly.

    python vb_addrcheck.py jillrt --n 4000
"""
import argparse
import audioop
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
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def read_indx(vdb_riff):
    """[(offset, name)] including the trailing sentinel."""
    blob = vdb_riff.get(b"indx")
    n = struct.unpack_from("<I", blob, 0)[0]
    out, p = [], 4
    for _ in range(n):
        off = struct.unpack_from("<I", blob, p)[0]
        p += 4
        nl = struct.unpack_from("<H", blob, p)[0]
        p += 2
        out.append((off, blob[p:p + nl].decode("latin-1")))
        p += nl
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="jillrt")
    ap.add_argument("--n", type=int, default=4000)
    ap.add_argument("--render-dir", default=None)
    a = ap.parse_args()

    d = L.VOICES[a.voice]
    rdir = a.render_dir or (REPO / "reveng" / "en-US" / a.voice /
                            "output" / "render")
    vin = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    vdb = V.Riff(V.read_encoded(d / f"{a.voice}8.vdb"))
    ver, udata = V.unit_version(vin)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(udata) // stride
    raw = np.frombuffer(udata, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    fi = raw[:, off["file_idx"]].astype(np.int64) \
        | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8)
    lp = raw[:, off["local_pos"]].astype(np.int64) \
        | (raw[:, off["local_pos"] + 1].astype(np.int64) << 8)
    dl = raw[:, off["dur_like"]].astype(np.int64) \
        | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8)

    indx = read_indx(vdb)
    data = vdb.get(b"data")
    n_rec = len(indx) - 1
    print(f"{a.voice}: {n:,} units, {n_rec:,} recordings, {len(data):,} B data")
    print(f"  render dir {rdir}")

    # --- OVERRUN: does each unit's span fit inside its own recording? ---
    starts = np.array([o for o, _ in indx], dtype=np.int64)
    ok_fi = (fi >= 0) & (fi < n_rec)
    rec_len = np.zeros(n, dtype=np.int64)
    rec_len[ok_fi] = starts[fi[ok_fi] + 1] - starts[fi[ok_fi]]
    end = lp * 8 + dl * 8
    over = ok_fi & (end > rec_len)
    print(f"\n  units whose file_idx is out of range: "
          f"{int((~ok_fi).sum()):,}")
    print(f"  units running PAST the end of their recording: "
          f"{int(over.sum()):,} / {n:,} ({100.0*over.sum()/n:.2f}%)")
    if over.any():
        ex = (end - rec_len)[over]
        print(f"    overrun bytes: median {np.median(ex):,.0f}  "
              f"p90 {np.percentile(ex,90):,.0f}  max {ex.max():,}")

    # --- OFF-BY-N: do the VDB bytes equal the render they were cut from? ---
    rnd = np.random.RandomState(7)
    cand = np.flatnonzero(ok_fi & (dl > 10) & ~over)
    if cand.size == 0:
        cand = np.flatnonzero(ok_fi & (dl > 10))
    pick = rnd.choice(cand, size=min(a.n, cand.size), replace=False)

    cache = {}

    def ulaw_of(name):
        if name not in cache:
            p = os.path.join(str(rdir), f"{name}.wav")
            if not os.path.isfile(p):
                cache[name] = None
            else:
                with wave.open(p) as w:
                    pcm = w.readframes(w.getnframes())
                cache[name] = audioop.lin2ulaw(pcm, 2)
            if len(cache) > 3000:
                cache.pop(next(iter(cache)))
        return cache[name]

    match = mism = nofile = 0
    shifts = {}
    for u in pick[:a.n]:
        f = int(fi[u])
        name = indx[f][1]
        src = ulaw_of(name)
        if src is None:
            nofile += 1
            continue
        s = int(lp[u]) * 8
        ln = max(8, min(int(dl[u]) * 8, 400))
        got = data[starts[f] + s:starts[f] + s + ln]
        want = src[s:s + ln]
        if len(want) < ln or len(got) < ln:
            continue
        if got == want:
            match += 1
        else:
            mism += 1
            # Which recording DO these bytes belong to? Search nearby indices.
            for k in range(-3, 4):
                if k == 0 or not (0 <= f + k < n_rec):
                    continue
                alt = ulaw_of(indx[f + k][1])
                if alt and alt[s:s + ln] == got:
                    shifts[k] = shifts.get(k, 0) + 1
                    break
            else:
                shifts["?"] = shifts.get("?", 0) + 1

    tot = max(match + mism, 1)
    print(f"\n  VDB bytes vs the render they were cut from "
          f"({match+mism:,} units sampled):")
    print(f"    MATCH    {match:7,d}  {100.0*match/tot:6.2f}%")
    print(f"    mismatch {mism:7,d}  {100.0*mism/tot:6.2f}%")
    if nofile:
        print(f"    render wav not found for {nofile:,} units")
    if shifts:
        print("    mismatches explained by a recording shift:")
        for k, v in sorted(shifts.items(), key=lambda kv: -kv[1]):
            lbl = f"file_idx {k:+d}" if k != "?" else "no nearby match"
            print(f"      {lbl:<22s} {v:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
