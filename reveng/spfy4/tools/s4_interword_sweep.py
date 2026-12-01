"""Inter-word gaps: the only thing so far that moved ACOUSTIC distance the
right way.

In the FE sweep, `SPFY_INTERWORD_MS=60` left unit agreement untouched (23.7%,
as expected -- inserting silence does not change which units get selected)
but improved acoustic distance to the S4 references (-0.0059, 57/96 chunks
better). Not significant at p=0.179, but it is the ONLY condition in this
entire session that moved distance downward at all.

It is also a DOCUMENTED S4 behaviour: S4 inserts ~60 ms inter-word gaps and
S3/spfy insert none (project_svr_kec65_2026_07_01).

Two things this settles:
  - whether there is a real optimum, or whether 60 ms was noise
  - whether inter-phrase gaps behave the same way

MULTIPLE COMPARISONS: this tests many values, so a lone p<0.05 is expected by
chance. Bonferroni-corrected thresholds are printed with the table; judge
against those, not against 0.05.

    /home/wags/.venvs/speechify/bin/python s4_interword_sweep.py
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import s4_join_sweep as js

OUTDIR = Path(r"/home/wags/ctmp/s4_iw_sweep")
CONTROL = "interword 40 (ctl)"

# HARD CAP: SILENCE_BUF is int16_t[320] (spfy_synth.c:3988) and the gap is
# clamped to its length (4008-4009). At 8 kHz that is 40 ms, so every value
# >= 40 renders identically -- the first pass tested 60/80/100/200 and got
# four bit-identical rows. The real domain is 0..40 ms; sweep that.
#
# The engine comment at spfy_synth.c:3993-3997 records that v4 shipped
# "eight 22-24ms inter-word silences", which is squarely inside this range.
CONDITIONS = [
    ("baseline (0ms)",     {}, None),
    ("interword 4",        {"SPFY_INTERWORD_MS": "4"}, None),
    ("interword 8",        {"SPFY_INTERWORD_MS": "8"}, None),
    ("interword 12",       {"SPFY_INTERWORD_MS": "12"}, None),
    ("interword 16",       {"SPFY_INTERWORD_MS": "16"}, None),
    ("interword 20",       {"SPFY_INTERWORD_MS": "20"}, None),
    ("interword 22",       {"SPFY_INTERWORD_MS": "22"}, None),
    ("interword 24",       {"SPFY_INTERWORD_MS": "24"}, None),
    ("interword 28",       {"SPFY_INTERWORD_MS": "28"}, None),
    ("interword 32",       {"SPFY_INTERWORD_MS": "32"}, None),
    (CONTROL,              {"SPFY_INTERWORD_MS": "40"}, None),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()
    rc = js.run_sweep(CONDITIONS, OUTDIR, args.workers, control=CONTROL)
    n = len(CONDITIONS) - 1
    print(f"\nBonferroni over {n} comparisons: "
          f"p < {0.05/n:.4f} for 0.05, p < {0.01/n:.5f} for 0.01")
    return rc


if __name__ == "__main__":
    sys.exit(main())
