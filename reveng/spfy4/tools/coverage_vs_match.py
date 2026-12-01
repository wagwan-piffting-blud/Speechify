"""Reconcile a 98%-vs-1% contradiction by measuring BOTH on the SAME files.

Two numbers that cannot both be right:

  `unit_reuse_rate.py`  98.1% of a held-out render's unit 3-GRAMS appear in
                        20 other same-office renders
  `selfmatch_test.py`   ~1% of that render's 40 ms AUDIO windows match a
                        haystack of other same-office renders

Meanwhile the minimal two-sentence probe agreed almost exactly -- 55% shared
3-grams, 58.7% of windows matching -- so the mechanism itself is sound.

The two corpus figures were computed over DIFFERENT file sets (the n-gram test
sampled the manifest; the self-match haystack was whatever subset had renders),
so they were never comparable. This computes both over one identical set, per
haystack size, so the disagreement has to resolve.

⚠ Prints the actual haystack file count at every step. A suspected cause of
the self-match number is that its `ours` haystack silently contained only a
handful of files, because it was built by looking renders up by audio path and
most lookups missed.
"""
import argparse
import collections
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import office_gap as og                                      # noqa: E402
import selfmatch_test as S                                   # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
UID_RE = re.compile(r"kind=HP uid=(\d+)")
NW = 24


def render_with_uids(text, out):
    env = dict(os.environ, SPFY_DUMP_PATH="1")
    r = subprocess.run([str(EXE), str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                        str(TOM / "tom.vcf"), text[:12000], str(out)],
                       capture_output=True, text=True, check=False,
                       timeout=900, env=env)
    if not Path(out).exists():
        return None, None
    x = og.load_wav(out)
    u = [int(m.group(1)) for m in UID_RE.finditer(r.stdout + r.stderr)]
    return x, u


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--office", default="fgz")
    ap.add_argument("--files", type=int, default=26)
    ap.add_argument("--windows", type=int, default=200)
    a = ap.parse_args()

    rows = [r for r in og.corpus() if r["office"] == a.office][:a.files]
    print(f"office {a.office}: {len(rows)} files WITH TEXT (this is the pool "
          f"both metrics will use)\n")
    if len(rows) < 8:
        print("too few")
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="cvm_"))
    print(f"rendering {len(rows)} files with SPFY_DUMP_PATH, {NW} workers")

    def work(i_r):
        i, r = i_r
        x, u = render_with_uids(r["text"], tmp / f"{i}.wav")
        return (x, u) if (x is not None and u) else (None, None)

    got = []
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        for x, u in ex.map(work, list(enumerate(rows))):
            if x is not None:
                got.append((x, u))
    print(f"  {len(got)} usable (audio + uid path)\n")
    if len(got) < 8:
        print("too few usable")
        return 1

    probe_x, probe_u = got[0]
    pool = got[1:]
    P = S.windows(probe_x.astype(np.float32), a.windows)
    print(f"probe: {len(probe_u)} units, {len(P)} speech windows\n")

    print(f"  {'haystack files':>15s}{'3-gram cov':>13s}{'2-gram cov':>13s}"
          f"{'audio >=0.90':>14s}{'audio med':>11s}")
    print("-" * 68)
    out = []
    pg3 = [tuple(probe_u[i:i + 3]) for i in range(len(probe_u) - 2)]
    pg2 = [tuple(probe_u[i:i + 2]) for i in range(len(probe_u) - 1)]
    for n in (1, 2, 5, 10, len(pool)):
        if n > len(pool):
            break
        sub = pool[:n]
        g3, g2 = set(), set()
        for _x, u in sub:
            g3 |= {tuple(u[i:i + 3]) for i in range(len(u) - 2)}
            g2 |= {tuple(u[i:i + 2]) for i in range(len(u) - 1)}
        c3 = sum(1 for g in pg3 if g in g3) / max(1, len(pg3))
        c2 = sum(1 for g in pg2 if g in g2) / max(1, len(pg2))
        hay = np.concatenate([x.astype(np.int16) for x, _u in sub])
        s = S.make_searcher(hay)
        v, _ = s.search(np.asarray(P), progress=False)
        v = np.asarray(v, float)
        del s
        rec = {"n_files": n, "cov3": c3, "cov2": c2,
               "audio_e90": float(100 * (v >= 0.90).mean()),
               "audio_med": float(np.median(v)),
               "hay_min": len(hay) / 8000 / 60}
        out.append(rec)
        print(f"  {n:>15d}{100*c3:>12.1f}%{100*c2:>12.1f}%"
              f"{100*(v>=0.90).mean():>13.1f}%{np.median(v):>11.4f}")

    print("\n  READ: if 3-gram coverage tracks the audio match, both earlier")
    print("        numbers were right and were simply measured on different")
    print("        file sets. If coverage stays ~98% while audio stays ~1%,")
    print("        the n-gram metric is the broken one.")
    p = DATA / "coverage_vs_match.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
