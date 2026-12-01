"""What the TRAINING data says about a word's pitch: over the archive clips whose pitch was measured from 2.1.5's
audio (archive_pitch.py output), every occurrence of the word, its pitch minus the clip's median (stored steps),
split by whether a pause follows. Tells a flat learned target that the data contradicts (the model under-fits) from
one the data agrees with.
  python phrase_pitch.py PITCH_DIR FE_DIR WORD[,WORD...] [--prev W] [--max-clips N]
     PITCH_DIR/<stem>.npy (2 x phones, 6): start / middle / end Hz, voiced share, length, timed; PITCH_DIR/_map.json"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    pd, fe = Path(sys.argv[1]), Path(sys.argv[2])
    want = sys.argv[3].lower().split(",")
    prev_w = arg("--prev", "").lower()
    mp = json.loads((pd / "_map.json").read_text())
    got = defaultdict(list)
    files = sorted(pd.glob("*.npy"))[:int(arg("--max-clips", 100000))]
    for f in files:
        ff = fe / f"{f.stem}.fe"
        if not ff.exists():
            continue
        a = np.load(f)
        hz = a[:, 1]
        ok = (hz > 40) & (a[:, 3] > 0.5)
        if ok.sum() < 40:
            continue
        st = np.where(ok, mp["a"] + mp["b"] * np.log(np.maximum(hz, 1.0)), np.nan)
        med = np.nanmedian(st)
        t = ff.read_text(encoding="utf-8", errors="replace")
        p0, last, prev = 0, 0, "^"
        toks = list(re.finditer(r"<[^>]*>", t))
        for k, m in enumerate(toks):
            tok = m[0]
            ph = re.findall(r"([a-z]+)\(p", tok)
            w = re.sub(r"[^a-z0-9']", "", tok[1:].split()[0].lower())
            nxt_gap = t[m.end():toks[k + 1].start()] if k + 1 < len(toks) else "pau("
            if w in want and (not prev_w or prev == prev_w) and 2 * (p0 + len(ph)) <= len(st):
                v = st[2 * p0:2 * (p0 + len(ph))]
                if np.isfinite(v).sum() >= 2:
                    got[(w, "pause after" if "pau(" in nxt_gap else "no pause")].append(float(np.nanmean(v) - med))
            p0 += len(ph)
            prev = w
    print(f"{len(files)} clips with measured pitch in {pd}" + (f"; only after '{prev_w}'" if prev_w else ""))
    for (w, ctx), v in sorted(got.items()):
        v = np.array(v)
        print(f"   {w:14s} {ctx:12s} n {len(v):5d}   median {np.median(v):+5.1f}   mean {v.mean():+5.1f}   middle half {np.percentile(v, 25):+5.1f} to {np.percentile(v, 75):+5.1f}")


if __name__ == "__main__":
    main()
