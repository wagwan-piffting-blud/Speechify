"""Move a SPFY_PIN_FILE ("phrase slot uid" lines) from one built voice's unit numbering to another's (test scaffold).
Kept units go through the two uid_map.npy files; restored units through build.json (same gap, same place in it).
  python pins_remap.py SRC_VOICE_DIR DST_VOICE_DIR PINS_IN PINS_OUT"""
import json
import sys
from pathlib import Path

import numpy as np


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    ms, md = np.load(src / "uid_map.npy"), np.load(dst / "uid_map.npy")
    back = {int(v): i for i, v in enumerate(ms)}
    bs, bd = json.loads((src / "build.json").read_text()), json.loads((dst / "build.json").read_text())
    dgap = {g["after_old_uid"]: g["new_uids"] for g in bd["gaps"]}
    new = {}
    for g in bs["gaps"]:
        for i, u in enumerate(g["new_uids"]):
            if g["after_old_uid"] not in dgap:
                sys.exit(f"gap after old unit {g['after_old_uid']} is not in {dst}")
            new[u] = dgap[g["after_old_uid"]][i]
    out = []
    for line in Path(sys.argv[3]).read_text().split("\n"):
        f = line.split()
        if len(f) != 3:
            continue
        u = int(f[2])
        out.append(f"{f[0]} {f[1]} {new[u] if u in new else int(md[back[u]])}")
    Path(sys.argv[4]).write_text("\n".join(out) + "\n")
    print(f"{len(out)} pins -> {sys.argv[4]}")


if __name__ == "__main__":
    main()
