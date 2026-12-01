"""The clips at positions [A, B) of the shuffled clean list, as a JSON {stem: 1} (for voice_labeller.sh's STEMS_JSON).
  source tom_env.sh; source donna_env.sh; S215_DENSE=... S215_FE=... python clean_stems.py A B OUT.json"""
import json
import sys
from pathlib import Path

import numpy as np

from tom_choice import DENSE, FE


def main():
    a, b = int(sys.argv[1]), int(sys.argv[2])
    stems = sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    stems = np.random.default_rng(1).permutation(stems).tolist()[a:b]
    Path(sys.argv[3]).write_text(json.dumps({s: 1 for s in stems}))
    print(f"{len(stems)} clips listed in {sys.argv[3]}")


if __name__ == "__main__":
    main()
