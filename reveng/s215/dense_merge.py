"""More labels for the CLEAN clips themselves: the plain decode leaves about half of a clean clip's half-phones
unlabelled (confidence under 1); the run labeller + gap decoder (labels_gap.py) confirm many of those from the same
audio. Writes a copy of the clip-label folder in which, for the listed clips, every half-phone the plain decode was
unsure of takes the labeller's unit (confidence 4.5). Where the plain decode was sure it stays as it is. Clips not
listed (dev, held-out) are copied unchanged, so scores stay comparable.
  python dense_merge.py DENSE_DIR LABELS_DIR OUT_DENSE_DIR"""
import json
import shutil
import sys
from pathlib import Path


def main():
    src, lab_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    n_clips = n_pos = n_was = n_add = n_agree = n_both = 0
    for f in sorted(src.glob("*.json")):
        lf = lab_dir / f.name
        if not lf.exists():
            shutil.copyfile(f, out / f.name)
            continue
        d = json.loads(f.read_text())
        lab = json.loads(lf.read_text())["labels"]
        for q in d["positions"]:
            s = str(2 * q["p"] + q["h"])
            n_pos += 1
            sure = 1.0 <= q["conf"] < 50 and q["unit"] >= 0
            n_was += sure
            if s in lab:
                if sure:
                    n_both += 1
                    n_agree += lab[s] == q["unit"]
                else:
                    q["unit"], q["conf"], q["contig"] = int(lab[s]), 4.5, False
                    n_add += 1
        (out / f.name).write_text(json.dumps(d))
        n_clips += 1
    print(f"{n_clips} clips, {n_pos} half-phones: the plain decode was sure of {n_was} ({100 * n_was / max(n_pos, 1):.1f}%); the labeller adds {n_add} "
          f"-> {100 * (n_was + n_add) / max(n_pos, 1):.1f}% labelled; where both have a label they agree {100 * n_agree / max(n_both, 1):.1f}% of {n_both}")


if __name__ == "__main__":
    main()
