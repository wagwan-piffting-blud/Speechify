"""Put back the phrase breaks a speaker's clip texts have lost (flattened line ends: "...RIVER ENTRANCE HIGH TIDE THIS
MORNING AT 505 LOW TIDE..."). Where 2.1.5's audio pauses 150 ms or more between two neighbouring words and the front
end sees no phrase end there, the text gets a comma, or a full stop when the pause is 330 ms or more (2.1.5's pauses
at commas: 0.16-0.25 s, at sentence ends: 0.39-0.47 s). The word after (or before) the pause must be a plain word
found in the text by aligning the front end's words with the text's; other pauses are left alone.
Writes OUT_DIR/<stem>.txt for every clip and links the clip's other files beside it, so OUT_DIR stands in for the
clip folder (S215_CLIPS, MTCUF_WAYBACK). The .fe files, the decode and everything after must then be redone.
  [source donna_env.sh;] S215_DENSE=DENSE_DIR python clip_breaks.py OUT_DIR"""
import difflib
import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from clip_pauses import fe_words, silences
from tom_choice import DENSE, FE
from tom_decode import TEXTS

MIN_PAUSE, STOP_PAUSE = 0.15, 0.33


def lost_breaks(stem):
    """[(pause s, index of the word before, words)] for pauses between neighbouring words with no phrase end."""
    d = json.loads((DENSE / f"{stem}.json").read_text())
    words = fe_words(FE / f"{stem}.fe")
    sure = sorted((q["start"] / 8000.0, 2 * q["p"] + q["h"]) for q in d["positions"] if q["conf"] >= 1.0)
    if not sure or not (TEXTS / f"{stem}.wav").exists():
        return [], words
    t = np.array([s[0] for s in sure])
    out = []
    for a, b in silences(stem)[0]:
        i = np.searchsorted(t, (a + b) / 2)
        if b - a < MIN_PAUSE or i == 0 or i >= len(sure):
            continue
        wl = max((k for k, w in enumerate(words) if w[1] <= sure[i - 1][1]), default=0)
        wr = min((k for k, w in enumerate(words) if w[2] >= sure[i][1]), default=len(words) - 1)
        if wr == wl + 1 and not words[wl][3]:
            out.append((b - a, wl))
    return out, words


def repair(stem, after):
    text = (TEXTS / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")
    brk, words = lost_breaks(stem)
    toks = text.split()
    plain = [re.sub(r"[^a-z']", "", t.lower()) for t in toks]
    names = [w[0].lower() for w in words]
    tok_of = {}
    for blk in difflib.SequenceMatcher(None, names, plain, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            tok_of[blk.a + k] = blk.b + k
    done = 0
    for dur, wl in brk:
        j = tok_of[wl + 1] - 1 if wl + 1 in tok_of else tok_of.get(wl, -1)
        if j < 0 or j >= len(toks) - 1 or not toks[j][-1].isalnum():
            continue
        toks[j] += "." if dur >= STOP_PAUSE else ","
        after[names[wl + 1]] += 1
        done += 1
    return " ".join(toks) + "\n", done, len(brk)


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    after = Counter()
    clips = changed = put = found = 0
    for p in sorted(DENSE.glob("*.json")):
        stem = p.stem
        if not (FE / f"{stem}.fe").exists() or not (TEXTS / f"{stem}.txt").exists():
            continue
        text, done, n = repair(stem, after)
        (out / f"{stem}.txt").write_text(text, encoding="utf-8")
        for f in TEXTS.glob(f"{stem}.*"):
            if f.suffix not in (".txt", ".fe") and not (out / f.name).exists():
                (out / f.name).symlink_to(f)
        clips += 1
        changed += done > 0
        put += done
        found += n
    print(f"{clips} clips written to {out}: {put} breaks put back in {changed} clips ({found} pauses of {MIN_PAUSE} s or more "
          f"between neighbouring words had no phrase end; the rest could not be placed in the text)")
    print("words most often following a restored break: " + ", ".join(f"{w} {c}" for w, c in after.most_common(20)))


if __name__ == "__main__":
    main()
