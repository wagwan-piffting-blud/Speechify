"""Where 2.1.5 paused in a clip, against where the front end breaks the clip's text into phrases.
Silences of 120 ms or more in the clip's audio, each placed between the nearest confidently labelled words; and the
phrase ends of the .fe. A pause with no phrase end there = the text we feed has lost a break 2.1.5 had.
  [source donna_env.sh;] S215_DENSE=DENSE_DIR python clip_pauses.py STEM [STEM...]   (or --all for totals only)"""
import json
import re
import sys

import numpy as np
import soundfile as sf

from tom_choice import DENSE, FE
from tom_decode import TEXTS


def fe_words(path):
    """Per word: (name, first slot, last slot, phrase end: "" none, "," or "." the phrase's own mark, "%" when a
    sentence ends there too)."""
    out, p, kind, closed = [], 0, ".", False
    for tok in re.findall(r"\{.|\}|%|<[^>]*>", path.read_text(encoding="utf-8", errors="replace")):
        if tok[0] == "{":
            kind, closed = tok[1], False
            continue
        if tok == "%":
            if closed and out:
                out[-1][3] = "%"
            continue
        if tok == "}":
            if out:
                out[-1][3] = kind
            closed = True
            continue
        closed = False
        body = tok[tok.find("[") + 1:tok.rfind("]")] if "[" in tok else ""
        n = sum("(p" in t for t in body.split())
        if n:
            out.append([tok[1:].split()[0], 2 * p, 2 * (p + n) - 1, ""])
            p += n
    return out


def fall(stem, t_end):
    """Pitch movement into a pause, semitones: the last 80 ms of voicing against the 80 ms before that."""
    import parselmouth
    if stem not in fall.cache:
        fall.cache.clear()
        pt = parselmouth.Sound(str(TEXTS / f"{stem}.wav")).to_pitch_ac(time_step=0.01, pitch_floor=110, pitch_ceiling=420)
        fall.cache[stem] = (pt.xs(), pt.selected_array["frequency"])
    tt, f0 = fall.cache[stem]
    v = f0[(tt > t_end - 0.6) & (tt <= t_end + 0.02)]
    v = v[v > 0]
    if len(v) < 16:
        return None
    return float(12 * np.log2(np.median(v[-8:]) / np.median(v[-16:-8])))


fall.cache = {}
KINDS = {}


def silences(stem):
    x, sr = sf.read(str(TEXTS / f"{stem}.wav"), dtype="float32")
    if x.ndim > 1:
        x = x.mean(1)
    hop = sr // 100
    e = np.array([np.sqrt(np.mean(x[i:i + hop] ** 2) + 1e-12) for i in range(0, len(x) - hop, hop)])
    quiet = e < 0.03 * np.percentile(e, 95)
    out, i = [], 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]:
                j += 1
            if j - i >= 12 and i > 0 and j < len(quiet):
                out.append((i / 100.0, j / 100.0))
            i = j
        else:
            i += 1
    return out, sr


def one(stem, show):
    d = json.loads((DENSE / f"{stem}.json").read_text())
    words = fe_words(FE / f"{stem}.fe")
    sure = sorted((q["start"] / 8000.0, 2 * q["p"] + q["h"]) for q in d["positions"] if q["conf"] >= 1.0)
    if not sure or not (TEXTS / f"{stem}.wav").exists():
        return 0, 0, 0
    sil, _ = silences(stem)
    t = np.array([s[0] for s in sure])
    ends = {w[2] for w in words if w[3]}
    n_pause = n_lost = 0
    for a, b in sil:
        i = np.searchsorted(t, (a + b) / 2)
        if i == 0 or i >= len(sure):
            continue
        sl, sr_ = sure[i - 1][1], sure[i][1]
        wl = max((k for k, w in enumerate(words) if w[1] <= sl), default=0)
        wr = min((k for k, w in enumerate(words) if w[2] >= sr_), default=len(words) - 1)
        if wr <= wl:
            continue
        n_pause += 1
        has_end = any(words[k][2] in ends for k in range(wl, wr))
        n_lost += not has_end
        if "--kinds" in sys.argv and wr == wl + 1:
            KINDS.setdefault(words[wl][3] or "lost", []).append((b - a, fall(stem, a)))
        if show:
            print(f"   pause {b - a:4.2f} s between '{words[wl][0]}' and '{words[wr][0]}'"
                  f"{'' if wr == wl + 1 else ' (' + str(wr - wl - 1) + ' unlabelled words between)'}: "
                  f"{'phrase end in the text' if has_end else 'NO phrase end in the text'}")
    if show:
        print(f"{stem}: {len(words)} words, {len(ends)} phrases in the text, {n_pause} placed pauses in 2.1.5's audio, {n_lost} without a phrase end")
    return len(ends), n_pause, n_lost


def main():
    if "--all" in sys.argv:
        tot = np.zeros(3, int)
        clips = 0
        for p in sorted(DENSE.glob("*.json")):
            if (FE / f"{p.stem}.fe").exists():
                tot += one(p.stem, False)
                clips += 1
        print(f"{clips} clips: {tot[0]} phrases in the texts, {tot[1]} placed pauses of 120 ms or more in 2.1.5's audio, "
              f"{tot[2]} of them ({100 * tot[2] / max(tot[1], 1):.1f}%) where the text has no phrase end")
        names = {"lost": "no phrase end in the text", ",": "comma phrase end", ".": "full-stop phrase end, same sentence",
                 "%": "sentence end"}
        for k, v in sorted(KINDS.items(), key=lambda kv: -len(kv[1])):
            du = np.array([x[0] for x in v])
            fl = np.array([x[1] for x in v if x[1] is not None])
            print(f"   {names.get(k, k):38s} {len(v):5d} pauses: length median {np.median(du):.2f} s (25-75%: {np.percentile(du, 25):.2f}-"
                  f"{np.percentile(du, 75):.2f}); pitch into the pause median {np.median(fl):+.1f} semitones, falling by 1 or more "
                  f"{100 * np.mean(fl <= -1):.0f}%, rising by 1 or more {100 * np.mean(fl >= 1):.0f}%")
    else:
        for stem in sys.argv[1:]:
            one(stem, True)


if __name__ == "__main__":
    main()
