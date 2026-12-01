"""How much of each decoded clip got a confident unit label.   python new_clean_summary.py DENSE_DIR"""
import json
import sys
from pathlib import Path


def main():
    for f in sorted(Path(sys.argv[1]).glob("*.json")):
        d = json.loads(f.read_text())
        pos = d.get("positions", [])
        sure = sum(q["unit"] >= 0 and q["conf"] >= 1.0 for q in pos)
        print(f"{f.stem}: {len(pos)} half-phones, confident {sure} ({100 * sure / max(len(pos), 1):.0f}%), speed {d.get('rho')}")


if __name__ == "__main__":
    main()
