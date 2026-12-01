#!/usr/bin/env python3
"""GATE: does each recording's `.txt` actually describe its audio?

⛔⛔ THE FAILURE THIS EXISTS TO CATCH IS SILENT AND EVERY OTHER CHECK PASSES.

CRS Tom, 2026-08-21: 424 recordings labelled with archived product text chosen
by a section matcher at score >= 0.80. Median word error against the ASR was
**0.102** -- every recording about 10% wrong. MFA aligned those wrong words onto
the audio and produced a perfectly self-consistent TextGrid, so:

    spfy_vb_verify --expect-clean        44 passed, 0 failed
    vb_alignaudit (FE vs TextGrid)       0.90-0.95, nothing below 0.90
    engine-free unit reconstruction      clean, indistinguishable from source
    unit spans / overlaps / addressing    0 defects

...and the voice rendered "message" as "niceage" and "transmitted" as
"transhated". The labels agreed with EACH OTHER; neither agreed with the
recording. `vb_alignaudit` cannot see this by construction -- it scores the FE
phone stream against the TextGrid, and both derive from the same wrong text.

⭐ WHAT MAKES THE ASR ADMISSIBLE HERE. Whisper heard the AUDIO and had no part
in choosing the text, so it is an independent witness. This is the one job ASR
is allowed in this project: as a DISCRIMINATOR, never as engine input for a
prosody comparison ([[feedback_crs_text_layers]]).

⚠ AND THE ONE THING IT CANNOT DO ALONE. ASR error and text error look identical
in isolation -- a high number means "these disagree", not "the text is wrong".
Two things make the reading safe:

  * the SHUFFLE control, computed here: every text scored against a DIFFERENT
    recording's transcript. If real and shuffled score alike, the ASR is too
    poor to judge anything and the gate must not be believed.
  * the reference distribution. Mara's hand-resolved corpus scores a median of
    **0.000** on this exact material and pipeline -- half her recordings match
    word for word. So an exact match is achievable here, and a corpus with no
    exact matches at all has a text problem, not an ASR problem.

⛔⛔ THIS GATE IS VACUOUS ON A TRANSCRIPT-ROUTED CORPUS. If the `.txt` WAS the
ASR output, word error is 0.000 by construction and the run proves nothing --
it is the same circularity that makes `.crs.txt` inadmissible as a synthesis
reference. Read `output/routes.json`: the gate judges the `product` rows and
says nothing whatever about the `asr` ones. For those, the label matches its
audio by construction and the risk moves elsewhere (ASR error becomes LABEL
error), which is a different measurement and this is not it.

    py vb_texttruth.py --dir <corpus audio dir>
    py vb_texttruth.py --dir <dir> --max-median 0.05 --max-p90 0.25
    py vb_texttruth.py --dir <dir> --drop-over 0.30 --out /home/wags/ctmp/bad.txt

Exit 0 if the corpus passes, 1 if it does not, 2 if it could not be judged.
"""
import argparse
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_sectmatch as SM               # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

NAME = re.compile(r"^([a-z0-9]+)_(\d{14})_(.+)$", re.I)


def norm(s):
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def wer(ref, hyp):
    """Levenshtein over words / len(ref). Unbounded above: a text ten times
    too long scores 10, which is the point -- those are not near misses."""
    if not ref:
        return 1.0
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1] / len(ref)


def _heard(stem, tdir):
    if tdir:
        p = Path(tdir) / f"{stem}.txt"
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() \
            else None
    m = NAME.match(stem)
    if not m:
        return None
    return SM.whisper_text(m.group(1).lower(), m.group(2), m.group(3))


def _one(args):
    p, tdir = args
    h = _heard(p.stem, tdir)
    if not h:
        return None
    return (p.stem, norm(p.read_text(encoding="utf-8", errors="replace")),
            norm(h))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True,
                    help="corpus dir of <stem>.txt beside <stem>.wav")
    ap.add_argument("--transcripts", default=None,
                    help="dir of <stem>.txt transcripts; default resolves "
                         "through the by-office wayback_whisper store")
    ap.add_argument("--max-median", type=float, default=0.05)
    ap.add_argument("--max-p90", type=float, default=0.25)
    ap.add_argument("--drop-over", type=float, default=None,
                    help="also write the stems scoring above this")
    ap.add_argument("--out", default=None)
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()

    files = sorted(Path(a.dir).glob("*.txt"))
    if not files:
        print(f"no .txt in {a.dir}", file=sys.stderr)
        return 2
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        rows = [r for r in ex.map(_one, [(p, a.transcripts) for p in files])
                if r]
    if not rows:
        print("no transcripts resolved -- cannot judge this corpus",
              file=sys.stderr)
        return 2

    real = np.array([wer(t, h) for _s, t, h in rows])
    # ⭐ SHUFFLE CONTROL: each text against the NEXT recording's transcript.
    # A gate that cannot fail for the right reason is not a gate.
    ctrl = np.array([wer(rows[i][1], rows[(i + 1) % len(rows)][2])
                     for i in range(len(rows))])

    print(f"{len(rows):,} of {len(files):,} recordings have a transcript\n")
    print(f"  {'quantile':<10s}{'real':>9s}{'shuffled':>11s}")
    for q in (10, 25, 50, 75, 90, 99):
        print(f"  p{q:<9d}{np.percentile(real, q):>9.3f}"
              f"{np.percentile(ctrl, q):>11.3f}")
    exact = int((real == 0.0).sum())
    print(f"\n  exact matches (WER 0.000): {exact:,} "
          f"({100.0 * exact / len(real):.1f}%)")
    for t in (0.15, 0.25, 0.40):
        print(f"  over {t:.2f}: {int((real > t).sum()):>5,} "
              f"({100.0 * (real > t).mean():.1f}%)")

    sep = float(np.median(ctrl) - np.median(real))
    print(f"\n  shuffled median - real median = {sep:+.3f}", end="")
    if sep < 0.15:
        print("   ⛔ the ASR cannot tell these apart; gate NOT credible")
        return 2
    print("   the test discriminates")

    worst = sorted(zip([r[0] for r in rows], real), key=lambda x: -x[1])[:8]
    print("  worst: " + ", ".join(f"{s}={v:.2f}" for s, v in worst))

    if a.drop_over is not None and a.out:
        bad = [s for s, v in zip([r[0] for r in rows], real)
               if v > a.drop_over]
        Path(a.out).write_text("\n".join(bad) + ("\n" if bad else ""),
                               encoding="utf-8")
        print(f"  wrote {len(bad):,} stems over {a.drop_over} -> {a.out}")

    med, p90 = float(np.median(real)), float(np.percentile(real, 90))
    ok = med <= a.max_median and p90 <= a.max_p90
    print(f"\n  GATE median {med:.3f} <= {a.max_median} and "
          f"p90 {p90:.3f} <= {a.max_p90}: "
          + ("PASS" if ok else "⛔ FAIL"))
    if not ok:
        print("  ⚠ Text that disagrees with its audio produces a TextGrid that "
              "agrees with itself. Nothing downstream will report this.",
              file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
