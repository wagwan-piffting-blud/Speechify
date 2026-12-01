"""Find autoregressive repetition loops in the Qwen renders.

`asr_compare` surfaced `st2_genph_5273` reading "dick" eleven times for a
four-word line. That is the AR failure mode -- the model falls into a loop and
never leaves -- and it is exactly the kind of recording that poisons a
concatenative corpus: the aligner will happily map the transcript onto the
first few repetitions and label the rest as more of the same phones, so the
units are cut from audio that says something the build believes it does not.

⛔ The StyleTTS2 arm is scored by the identical rule. StyleTTS2 is not
autoregressive in the same way and should show far fewer, which is what makes
the count meaningful rather than a property of the detector.

Two independent detectors, because either alone has an obvious failure:
  - RUN: the same word repeated >= `--run` times in a row in the hypothesis
    while the reference never repeats it that often
  - BLOAT: hypothesis materially longer than the reference

A stem flagged by either goes on the drop list; the transcript comparison is
printed so the call can be checked by eye.
"""
import csv
import argparse
from itertools import groupby


def load(p):
    out = {}
    with open(p, encoding="utf-8") as f:
        for d in csv.DictReader(f):
            try:
                out[d["stem"]] = (d["ref"].split(), d["hyp"].split())
            except KeyError:
                pass
    return out


def max_run(ws):
    return max((len(list(g)) for _k, g in groupby(ws)), default=0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", action="append", required=True,
                    metavar="TAG=CSV")
    ap.add_argument("--run", type=int, default=4)
    ap.add_argument("--bloat", type=float, default=1.6)
    ap.add_argument("--min-ref", type=int, default=3)
    ap.add_argument("--out", default=None, help="write flagged stems here")
    ap.add_argument("--out-tag", default=None,
                    help="which arm's flags to write")
    a = ap.parse_args()

    flagged = {}
    for spec in a.csv:
        tag, p = spec.split("=", 1)
        rows = load(p)
        hits = []
        for stem, (ref, hyp) in rows.items():
            if len(ref) < a.min_ref:
                continue
            why = []
            if max_run(hyp) >= a.run and max_run(hyp) > max_run(ref):
                why.append(f"run{max_run(hyp)}")
            if len(hyp) >= a.bloat * len(ref) and len(hyp) - len(ref) >= 4:
                why.append(f"bloat{len(hyp)}/{len(ref)}")
            if why:
                hits.append((stem, ",".join(why), ref, hyp))
        hits.sort()
        flagged[tag] = hits
        print(f"{tag}: {len(hits)} of {len(rows)} flagged "
              f"({100.0 * len(hits) / max(len(rows), 1):.2f}%)")
        for stem, why, ref, hyp in hits[:10]:
            print(f"  {stem:<20} {why}")
            print(f"      ref: {' '.join(ref)[:92]}")
            print(f"      hyp: {' '.join(hyp)[:92]}")

    if a.out and a.out_tag in flagged:
        stems = sorted(s for s, _w, _r, _h in flagged[a.out_tag])
        with open(a.out, "w", encoding="utf-8") as f:
            f.write("\n".join(stems) + ("\n" if stems else ""))
        print(f"\nwrote {len(stems)} stems -> {a.out}")


if __name__ == "__main__":
    main()
