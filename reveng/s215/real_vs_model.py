"""A text the model rendered (word_pitch.py's .words.json) against a REAL 2.1.5 recording of the same text: per word,
the pitch 2.1.5 spoke (measured from the recording, in the voice's stored steps), the pitch the model asked for, and
the pitch of the units it chose. An off-air recording can sit a little high or low as a whole, so each column is also
given relative to its own median over the matched words.
  python real_vs_model.py WORDS.json FA_DIR STEM MAP.json [--floor 60] [--ceil 260] [--words w1,w2] [--all]
     FA_DIR/STEM.wav + STEM.TextGrid (word tier); MAP.json {"a", "b"}: stored = a + b * ln(Hz)
Prints the summary (how much of the real pitch movement the targets / the chosen units follow), then the listed words,
or without --words the words where the chosen units sit 4+ steps under the real ones."""
import json
import os
import sys
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import parselmouth


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def tg_words(path):
    out, tier, rec = [], None, {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("name ="):
            tier = line.split("=", 1)[1].strip().strip('"')
        elif tier == "words" and line.startswith(("xmin", "xmax", "text")):
            k, v = (s.strip() for s in line.split("=", 1))
            rec[k] = v.strip('"')
            if k == "text":
                if rec.get("text") and rec["text"] not in ("sil", "sp", "spn") and "xmin" in rec:
                    out.append((rec["text"].lower(), float(rec["xmin"]), float(rec["xmax"])))
                rec = {}
    return out


def track(snd, floor, ceil):
    """Pitch at 5 ms steps, kept only where the autocorrelation and the cross-correlation tracker agree within 10%:
    on creak one of them jumps an octave (a real 70 Hz read as 245), and off-air that happens at most phrase ends.
    RVM_TRACK=ac: the autocorrelation tracker alone, as every score before 2026-11-29 late used."""
    ac = snd.to_pitch_ac(time_step=0.005, pitch_floor=floor, pitch_ceiling=ceil)
    fa, t = ac.selected_array["frequency"], ac.xs()
    if os.environ.get("RVM_TRACK") == "ac":
        return fa, t
    fc = snd.to_pitch_cc(time_step=0.005, pitch_floor=floor, pitch_ceiling=ceil).selected_array["frequency"]
    n = min(len(fa), len(fc))
    fa, fc, t = fa[:n], fc[:n], t[:n]
    ok = (fa > 0) & (fc > 0) & (np.maximum(fa, fc) < 1.1 * np.minimum(fa, fc))
    return np.where(ok, fc, 0.0), t


def compare(table, grid, wav, mp, floor=60.0, ceil=260.0):
    """-> [(index in table, table row, real pitch, real pitch at the word's end)] for the words both sides have, n words in the recording"""
    words = tg_words(grid)
    f0, t = track(parselmouth.Sound(str(wav)), floor, ceil)

    def real(t0, t1):
        v = f0[(t >= t0) & (t <= t1)]
        v = v[v > 0]
        if len(v) < 3:
            return np.nan, np.nan
        st = mp["a"] + mp["b"] * np.log(v)
        return float(np.median(st)), float(np.median(st[-max(3, len(st) // 4):]))

    sm = SequenceMatcher(None, [x["w"] for x in table], [w for w, _, _ in words], autojunk=False)
    rows = []
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            rows.append((blk.a + k, table[blk.a + k], *real(*words[blk.b + k][1:])))
    return rows, len(words)


def main():
    table = json.loads(Path(sys.argv[1]).read_text())
    fa, stem = Path(sys.argv[2]), sys.argv[3]
    mp = json.loads(Path(sys.argv[4]).read_text())
    only = [w for w in arg("--words", "").lower().split(",") if w]
    words = tg_words(fa / f"{stem}.TextGrid")
    snd = parselmouth.Sound(str(fa / f"{stem}.wav"))
    f0, t = track(snd, float(arg("--floor", 60)), float(arg("--ceil", 260)))

    def real(t0, t1):
        v = f0[(t >= t0) & (t <= t1)]
        v = v[v > 0]
        if len(v) < 3:
            return np.nan, np.nan
        st = mp["a"] + mp["b"] * np.log(v)
        return float(np.median(st)), float(np.median(st[-max(3, len(st) // 4):]))

    sm = SequenceMatcher(None, [x["w"] for x in table], [w for w, _, _ in words], autojunk=False)
    rows = []
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            x = table[blk.a + k]
            r, re_ = real(*words[blk.b + k][1:])
            rows.append((blk.a + k, x, r, re_))
    ok = [(i, x, r, re_) for i, x, r, re_ in rows if np.isfinite(r) and np.isfinite(x["asked"]) and np.isfinite(x["chosen"])]
    R = np.array([r for _, _, r, _ in ok])
    A = np.array([x["asked"] for _, x, _, _ in ok])
    C = np.array([x["chosen"] for _, x, _, _ in ok])
    mR, mA, mC = np.median(R), np.median(A), np.median(C)
    print(f"{stem}: {len(table)} words rendered, {len(words)} in the recording, {len(rows)} matched, {len(ok)} with pitch on both sides")
    print(f"   median pitch (stored steps): real {mR:.1f}, asked {mA:.1f}, chosen {mC:.1f}")
    print(f"   spread between words (standard deviation): real {R.std():.2f}, asked {A.std():.2f}, chosen {C.std():.2f}")
    print(f"   follows the real word-to-word movement: asked r = {np.corrcoef(R, A)[0, 1]:.2f} (slope {np.polyfit(R - mR, A - mA, 1)[0]:.2f}), "
          f"chosen r = {np.corrcoef(R, C)[0, 1]:.2f} (slope {np.polyfit(R - mR, C - mC, 1)[0]:.2f})")
    print(f"   typical miss per word (median |difference|, each side relative to its own median): asked {np.median(np.abs((A - mA) - (R - mR))):.2f}, "
          f"chosen {np.median(np.abs((C - mC) - (R - mR))):.2f}; words with the chosen units 4+ steps under real: {int(np.sum((C - mC) - (R - mR) <= -4))}, "
          f"4+ over: {int(np.sum((C - mC) - (R - mR) >= 4))}")
    print("   word              real  asked chosen (each minus its median)   end of word: real asked chosen (absolute)   cuts")
    for i, x, r, re_ in ok:
        d = (x["chosen"] - mC) - (r - mR)
        if "--all" in sys.argv or (only and x["w"] in only) or (not only and d <= -4):
            print(f"   {i:4d} {x['w']:14s} {r - mR:+5.1f} {x['asked'] - mA:+5.1f} {x['chosen'] - mC:+5.1f}"
                  f"                               {re_:6.1f} {x['asked_end']:6.1f} {x['chosen_end']:6.1f}             {x['cuts']}{'+' if x['cut_before'] else ''}")


if __name__ == "__main__":
    main()
