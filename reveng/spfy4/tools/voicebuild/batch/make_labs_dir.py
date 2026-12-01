"""Create `.lab` from `.fe` for a batch, in any directory.

`make_st2_labs.py` hardcodes the shipped audio dir. This is the same logic --
the SAME `vb_fe.parse_words`, so the two paths cannot drift -- against a
directory given on the command line, because each arm here stages into its own
tree rather than mutating the one every previous build used.

⚠ The label must be what the engine SPOKE, not the text it was fed. The FE
rewrites before speaking ("51" -> "fifty wun"), and an aligner handed the
original text is being told the audio contains words it does not
([[feedback_txt_is_ground_truth_not_fe]]).
"""
import os
import sys
from pathlib import Path

HERE = r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild"
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import vb_fe  # noqa: E402


def main():
    d = Path(sys.argv[1])
    force = "--force" in sys.argv
    made = skip = empty = 0
    for fe in sorted(d.glob("*.fe")):
        lab = fe.with_suffix(".lab")
        if lab.exists() and not force:
            skip += 1
            continue
        try:
            words = vb_fe.parse_words(fe.read_text(encoding="utf-8",
                                                   errors="replace"))
        except Exception as e:
            print(f"  {fe.name}: {type(e).__name__} {e}")
            empty += 1
            continue
        toks = [w for w in words if w]
        if not toks:
            empty += 1
            continue
        lab.write_text(" ".join(toks) + "\n", encoding="utf-8")
        made += 1
    print(f"{made} .lab written, {skip} already present, {empty} with no words"
          f"  in {d}")


if __name__ == "__main__":
    main()
