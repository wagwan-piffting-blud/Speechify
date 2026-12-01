#!/usr/bin/env python3
"""Recompute the durt CART leaves for our voice, keeping Tom's tree structure.

`durt` predicts **f0_context**, not duration -- confirmed three ways: the
engine-validated call site (`spfy_viterbi_replay.c` passes `cand->f0_context`
to `spfy_cost_d`), the existing pipeline accumulating `uf['f0_context']`, and
our own R^2 = 0.94 fit of f0_context against log(duration). The other call
site, `spfy_score_one.c`, passes `dur_like` and is a diagnostic that disagrees
with the engine.

⚠ `build_voice_pipeline` ships `SKIP_DURT_RECOMPUTE = True`, justified in its
own comment by "DUR_WEIGHT=0 means these only affect WSOLA output duration,
not unit selection". **That premise does not hold here**: the VCF this voice
loads has `DUR_WEIGHT = .2`, so the leaves are inside the selection cost and
keeping Tom's means would score our units against a different voice's
statistics. This overrides the flag.

`f0tr` is deliberately left as Tom's. Its leaves predict `f0_start` in the
template's quantised scale, and `vb_build1` now writes our f0 bytes calibrated
to exactly that distribution (median 118, sd 6.3), so Tom's leaves apply. That
stops being true the moment the f0 scaling changes.

    python vb_trees_apply.py <voice.vin>
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    from pathlib import Path
    vin = Path(sys.argv[1])
    tom = REPO / "en-US" / "tom" / "tom.vin"

    sys.path.insert(0, str(REPO / "reveng"))
    import build_voice_pipeline as BP
    if BP.SKIP_DURT_RECOMPUTE:
        print("overriding SKIP_DURT_RECOMPUTE (DUR_WEIGHT is .2, not 0)")
        BP.SKIP_DURT_RECOMPUTE = False
    BP.step5_build_trees(vin.stem, str(vin), str(tom))
    return 0


if __name__ == "__main__":
    sys.exit(main())
