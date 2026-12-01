#!/usr/bin/env python3
"""Print one resolved case in full: heard, the reviewer's span, and candidates.

The matcher scored 0.0% at section granularity and 26.8% at period, and "both"
also scored 0.0% -- which only happens if whole-section candidates always
outscore the period that the reviewer actually chose. That is a statement about
the data, not the scorer, so look at the data.

    python vb_sectdebug.py --n 3
"""
import argparse
import json
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DECISIONS  # noqa: E402
import vb_sectmatch as M  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--speaker", default=None)
    a = ap.parse_args()

    iem = M.iem_index()
    dec = json.loads(Path(DECISIONS).read_text(encoding="utf-8"))
    res = [(k, v) for k, v in dec.items()
           if v.get("resolved") and v.get("span")
           and (not a.speaker or v.get("speaker") == a.speaker)]

    shown = 0
    for _digest, v in res:
        pids = v.get("pids") or []
        body = next((iem[p] for p in pids if p in iem), None)
        if not body:
            continue
        heard = M.whisper_text(v["office"], v["timestamp"], v["stem"])
        if not heard:
            continue
        shown += 1
        print("=" * 78)
        print(f"{v['office']}/{v['stem']}  pil={v['pil']}  k={v.get('k')}  "
              f"speaker={v.get('speaker')}")
        print(f"\n  HEARD ({len(M.toks(heard))} tok):\n    {heard[:420]}")
        print(f"\n  REVIEWER SPAN ({len(M.toks(v['span']))} tok):"
              f"\n    {v['span'][:420]}")
        ht = M.toks(heard)
        for gran in ("section", "period"):
            cands = M.candidates(body, gran)
            scored = sorted(((M.f1(M.toks(t), ht), lab, t) for lab, t in cands),
                            reverse=True)[:4]
            print(f"\n  top {gran} candidates ({len(cands)} total):")
            for sc, lab, t in scored:
                vs = M.f1(M.toks(t), M.toks(v["span"]))
                print(f"    {sc:.3f} vs-heard  {vs:.3f} vs-span  {lab:<22s} "
                      f"{t[:110]}")
        if shown >= a.n:
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
