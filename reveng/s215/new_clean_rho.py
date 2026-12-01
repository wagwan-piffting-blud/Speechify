"""The playback speed the frame tracker found for each clip, as wb_dense.py's --rho-file.
  python new_clean_rho.py FRAME_DENSE_DIR OUT.json"""
import json
import sys
from pathlib import Path


def main():
    out = {f.stem: round(float(json.loads(f.read_text())["rho"]), 3) for f in sorted(Path(sys.argv[1]).glob("*.json"))}
    Path(sys.argv[2]).write_text(json.dumps(out))
    print(out)


if __name__ == "__main__":
    main()
