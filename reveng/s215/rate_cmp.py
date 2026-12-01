"""Word lengths of a model render against a real recording of the same text, both timed by the SAME forced aligner
(fa_align.py), so the two are measured alike.
  python rate_cmp.py MODEL.wav MODEL_TEXT.txt REAL.TextGrid [--words w1,w2]
Prints the overall ratio (model / real, median over matched words), pause lengths at matching places, and the listed
words (or the 12 words furthest from the overall ratio)."""
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

import fa_align as FA
from real_vs_model import tg_words


def compare(wav, text, grid):
    """-> [(word, model length s, real length s, model pause after, real pause after (nan = not comparable))]"""
    words = [w for w in (re.sub(r"[^a-z']", "", x.lower()) for x in text.split()) if w]
    m = [(w.lower(), a, b) for w, a, b, _ in FA.align(wav, words)]
    r = tg_words(grid)
    sm = SequenceMatcher(None, [w for w, _, _ in m], [w for w, _, _ in r], autojunk=False)
    rows = []
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            (w, a, b), (_, c, d) = m[blk.a + k], r[blk.b + k]
            gm = m[blk.a + k + 1][1] - b if blk.a + k + 1 < len(m) else 0.0
            gr = r[blk.b + k + 1][1] - d if k + 1 < blk.size else np.nan
            rows.append((w, b - a, d - c, gm, gr))
    return rows


def main():
    wav, text, grid = sys.argv[1], Path(sys.argv[2]).read_text(), sys.argv[3]
    only = sys.argv[sys.argv.index("--words") + 1].lower().split(",") if "--words" in sys.argv else []
    rows = compare(wav, text, grid)
    ratio = np.array([x[1] / max(x[2], 0.02) for x in rows])
    med = float(np.median(ratio))
    tm, tr = sum(x[1] for x in rows), sum(x[2] for x in rows)
    print(f"{len(rows)} words matched; word length model / real: median {med:.2f}, total {tm / tr:.2f} ({tm:.1f} s vs {tr:.1f} s)")
    pm = [(x[3], x[4]) for x in rows if np.isfinite(x[4]) and (x[3] > 0.12 or x[4] > 0.12)]
    if pm:
        print(f"pauses after matched words (either side over 120 ms): {len(pm)}; model total {sum(a for a, _ in pm):.2f} s, real {sum(b for _, b in pm):.2f} s; "
              f"model has one where real has none {sum(a > 0.12 and b < 0.06 for a, b in pm)}, real has one where the model has none {sum(b > 0.12 and a < 0.06 for a, b in pm)}")
    order = np.argsort(-np.abs(np.log(ratio / med)))
    show = [i for i in range(len(rows)) if rows[i][0] in only] if only else sorted(order[:12])
    for i in show:
        w, a, b, gm, gr = rows[i]
        print(f"   {w:14s} model {1000 * a:5.0f} ms  real {1000 * b:5.0f} ms  ratio {a / max(b, 0.02):.2f}   pause after: model {1000 * gm:4.0f} real {1000 * gr:4.0f}")


if __name__ == "__main__":
    main()
