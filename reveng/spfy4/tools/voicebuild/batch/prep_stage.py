"""Put a render batch into the shape `stage_batch.py` expects.

⛔ `stage_batch.py` PREPENDS `st2_` to every id, because that prefix is what
`vb_corpus.c:1002` keys `is_rvc` on and a batch without it competes against her
real audio instead of deferring to it. Our render stems already carry the
prefix, so feeding them straight in would produce `st2_st2_px0000_0` -- which
still matches the prefix test and would therefore have shipped silently, just
with unusable names.

So the id is stripped here and the wav hardlinked under the bare name; the
prefix goes back on exactly once, in the staging step that owns it.

⚠ The batch directory is an ARGUMENT, not a constant. It used to be three
module-level paths that had to be edited per batch, which is the same shape as
the two bugs that shipped a voice aligned against a stale dictionary and a
repair pass that skipped every file it was given.
"""
import argparse
import os
import shutil
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", required=True,
                    help=r"batch dir holding wavs\ and plan.tsv")
    ap.add_argument("--wavs", default=None, help="default <batch>\\wavs")
    ap.add_argument("--plan", default=None, help="default <batch>\\plan.tsv")
    ap.add_argument("--out", default=None, help="default <batch>\\bare")
    ap.add_argument("--texts", default=None,
                    help="default <batch>\\texts_all.txt")
    a = ap.parse_args()

    src = a.wavs or os.path.join(a.batch, "wavs")
    plan = a.plan or os.path.join(a.batch, "plan.tsv")
    dst = a.out or os.path.join(a.batch, "bare")
    out_txt = a.texts or os.path.join(a.batch, "texts_all.txt")

    for p in (src, plan):
        if not os.path.exists(p):
            print(f"⛔ {p} does not exist")
            return 2

    os.makedirs(dst, exist_ok=True)
    rows, miss = [], []
    for ln in open(plan, encoding="utf-8"):
        f = ln.rstrip("\n").split("\t")
        if len(f) < 3 or f[0] == "stem":
            continue
        stem, _ref, text = f[0], f[1], f[2]
        bare = stem[4:] if stem.startswith("st2_") else stem
        s = os.path.join(src, stem + ".wav")
        if not os.path.exists(s):
            miss.append(stem)
            continue
        d = os.path.join(dst, bare + ".wav")
        if os.path.exists(d):
            os.remove(d)
        try:
            os.link(s, d)
        except OSError:
            shutil.copy2(s, d)
        rows.append(f"{bare}|{text}")

    if not rows:
        print(f"⛔ nothing staged from {src}")
        return 2
    with open(out_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    print(f"{len(rows):,} bare-named wavs -> {dst}")
    print(f"{len(rows):,} lines -> {out_txt}")
    print(f"after staging these become st2_{rows[0].split('|')[0]} ...")
    if miss:
        print(f"⛔ {len(miss)} planned renders had NO WAV and were dropped: "
              f"{', '.join(miss[:5])}{' ...' if len(miss) > 5 else ''}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
