"""Do the archive transcripts put the phrase breaks where 2.1.5 paused? Per pair of neighbouring words of a clip:
the pause the front end writes between them for the TRANSCRIPT's punctuation (none / comma-like / sentence-like)
against the silence the forced aligner finds between them in the off-air audio.
A break 2.1.5 made that the transcript lacks (or the reverse) gives every half-phone near it the wrong position
features, and those are the places where the selector's prediction fails and a "correction" gets written.
  python break_check.py CLIPS_FA_DIR FE_DIR [--gap 0.15] [--labels LABELS_DIR]
     --labels: also how the labels (labels_final.py) fall around mismatched breaks"""
import json
import re
import sys
from pathlib import Path

import numpy as np


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def fe_seq(path):
    """[(word, n phones, pause written BEFORE it in ms or 0)] for the words that have phones"""
    out, pau = [], 0
    for tok in re.findall(r"<[^>]*>|pau\(p[^)]*\)", path.read_text(encoding="utf-8", errors="replace")):
        if tok.startswith("pau"):
            m = re.match(r"pau\(p(\d+)\)", tok)
            pau = max(pau, int(m[1]) if m else 1)
            continue
        n = tok.count("(p")
        if n:
            out.append((tok[1:].split()[0], n, pau))
            pau = 0
    return out


def grid(path):
    return [(w, float(a), float(b)) for a, b, w in re.findall(r'xmin = ([\d.]+)\s+xmax = ([\d.]+)\s+text = "([^"]+)"', path.read_text())]


def main():
    clips, fe_dir = Path(sys.argv[1]), Path(sys.argv[2])
    gap_min = float(arg("--gap", 0.15))
    lab_dir = arg("--labels", "")
    rows = []
    near = {"match": [0, 0, 0], "transcript has a break, audio none": [0, 0, 0], "audio pauses, transcript has none": [0, 0, 0]}
    used = 0
    for f in sorted(fe_dir.glob("*.fe")):
        g = clips / f"{f.stem}.TextGrid"
        if not g.exists():
            continue
        fw, ws = fe_seq(f), grid(g)
        fw_l = [x for x in fw if re.sub(r"[^a-z']", "", x[0].lower())]
        if len(fw_l) != len(ws) or len(fw_l) != len(fw):
            continue
        used += 1
        lab = json.loads((Path(lab_dir) / f"{f.stem}.json").read_text()) if lab_dir and (Path(lab_dir) / f"{f.stem}.json").exists() else None
        p0 = 0
        for i in range(len(fw)):
            if i:
                gap = ws[i][1] - ws[i - 1][2]
                rows.append((fw[i][2], gap))
                if lab is not None:
                    fe_b, au_b = fw[i][2] >= 50, gap >= gap_min
                    k = "match" if fe_b == au_b else "transcript has a break, audio none" if fe_b else "audio pauses, transcript has none"
                    sl = range(max(0, 2 * p0 - 8), 2 * p0 + 8)
                    near[k][0] += len(sl)
                    near[k][1] += sum(lab["kind"].get(str(s)) == "confirmed" for s in sl)
                    near[k][2] += sum(lab["kind"].get(str(s)) == "corrected" for s in sl)
            p0 += fw[i][1]
    r = np.array(rows)
    fe_p, gap = r[:, 0], r[:, 1]
    print(f"{used} clips, {len(r)} word boundaries; audio pause = at least {gap_min:.2f} s of silence between the two words")
    for name, m in (("transcript: no break", fe_p < 50), ("transcript: comma-like (under 300 ms written)", (fe_p >= 50) & (fe_p < 300)), ("transcript: sentence-like (300 ms or more)", fe_p >= 300)):
        if m.any():
            print(f"   {name:48s} {int(m.sum()):7d} boundaries: audio pauses at {100 * np.mean(gap[m] >= gap_min):5.1f}%; silence median {np.median(gap[m]):.2f} s, "
                  f"10th-90th percentile {np.percentile(gap[m], 10):.2f}-{np.percentile(gap[m], 90):.2f}")
    fe_b, au_b = fe_p >= 50, gap >= gap_min
    print(f"   of the audio's pauses, the transcript has NO break at {100 * np.mean(~fe_b[au_b]):.1f}% ({int((au_b & ~fe_b).sum())}); "
          f"of the transcript's breaks, the audio has no pause at {100 * np.mean(~au_b[fe_b]):.1f}% ({int((fe_b & ~au_b).sum())})")
    if lab_dir:
        print("   labels within 4 phones of a word boundary:")
        for k, (n, a, b) in near.items():
            print(f"      {k:36s} {n:8d} half-phones: confirmed {100 * a / max(n, 1):5.1f}%, corrected {100 * b / max(n, 1):5.2f}%")


if __name__ == "__main__":
    main()
