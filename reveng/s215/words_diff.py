"""The words two renders of one text play differently (word_pitch.py's .words.json): per changed word, the pitch asked
for at its lowest point against the lowest voiced unit each render chose, and recording changes.
  S215_VD=VOICE python words_diff.py A.words.json B.words.json
Pitch in stored steps (Tom: 102 is about 62 Hz, 110 about 85 Hz, 118 about 116 Hz)."""
import json
import sys
from pathlib import Path

import numpy as np

from rank_fit import Voice
from tom_choice import VD


def main():
    a, b = (json.loads(Path(p).read_text()) for p in sys.argv[1:3])
    mid = Voice(VD).f0_start.astype(float)

    def low(us):
        v = [mid[u] for u in us if mid[u] > 20]
        return min(v) if v else np.nan

    n = 0
    for k, (x, y) in enumerate(zip(a, b)):
        if x["units"] == y["units"]:
            continue
        n += 1
        ask = [100.0 * 2.0 ** (r[2] / 12.0) for r in x["hp"] if r[6] > 0.8 and r[2]]
        ctx = (a[k - 1]["w"] if k else "^") + f" [{x['w']}] " + (a[k + 1]["w"] if k + 1 < len(a) else "$")
        print(f"{k:4d} {ctx:44s} lowest asked {min(ask) if ask else float('nan'):6.1f}   lowest chosen {low(x['units']):5.0f} -> {low(y['units']):5.0f}   "
              f"ends {x['chosen_end']:5.0f} -> {y['chosen_end']:5.0f}   cuts {x['cuts'] + x['cut_before']} -> {y['cuts'] + y['cut_before']}")
    ca, cb = (sum(x["cuts"] + x["cut_before"] for x in t) for t in (a, b))
    print(f"{n} of {len(a)} words differ; recording changes {ca} -> {cb}")


if __name__ == "__main__":
    main()
