"""Measure the PAUSE PLAN: how long S4 rests at each punctuation class, and
how long we rest, for the same text.

Two independent lines of evidence now point at pauses:
  * the affected-areas sentence runs +1.44s long for us with the word content
    confirmed correct BY EAR -- five commas, so ~290ms each is the whole
    residual;
  * INDHWONW1's extra time is 56% boundary, 44% articulation.

Pauses are detected by ENERGY, not taken from the alignment: Whisper word
boundaries are not reliable to the tens of milliseconds this needs, and on
our own renders we only have word ONSETS anyway (no ends). The alignment is
used only to decide WHICH text position a detected pause belongs to.

Threshold is peak-34 dB, the VAD level this project already established, with
a noise-floor guard so an off-air recording's hiss is not mistaken for
speech.

    python crs_pause_map.py [stem ...]
"""
import json
import os
import re
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).parent))
from tobi_map import TOM, EXE, SR

REF_DIRS = [Path(r"/home/wags/ctmp/extra_refs"), Path(r"/home/wags/ctmp/nws_direct")]
FRAME, HOP = 0.020, 0.005      # seconds
MIN_PAUSE = 0.040              # ignore anything shorter
VAD_DB = -34.0                 # relative to peak; project-established


def rms_env(x, sr):
    n, h = int(FRAME * sr), int(HOP * sr)
    if len(x) < n:
        return np.zeros(1), h / sr
    m = 1 + (len(x) - n) // h
    idx = np.arange(n)[None, :] + h * np.arange(m)[:, None]
    return np.sqrt(np.mean(x[idx] ** 2, axis=1) + 1e-12), h / sr


def silences(x, sr):
    """[(start, end)] of low-energy runs >= MIN_PAUSE."""
    e, hop = rms_env(x, sr)
    db = 20 * np.log10(e / (e.max() + 1e-12) + 1e-12)
    floor = np.percentile(db, 5)
    thr = max(VAD_DB, floor + 6.0)      # never dip into the noise floor
    quiet = db < thr
    out, i = [], 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]:
                j += 1
            if (j - i) * hop >= MIN_PAUSE:
                out.append((i * hop, j * hop))
            i = j
        else:
            i += 1
    return out


def render(text):
    out = Path(r"/home/wags/ctmp/_pm.wav")
    wev = Path(r"/home/wags/ctmp/_pm.wev")
    env = os.environ.copy()
    for e in [e for e in env if e.startswith("SPFY_")]:
        env.pop(e, None)
    env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    subprocess.run([EXE, str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                    str(TOM / "tom.vcf"), text, str(out)],
                   capture_output=True, env=env, check=False)
    x, sr = sf.read(str(out), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    ons = [int(l.split()[0]) / SR for l in wev.read_text().splitlines()
           if l.split()]
    return x, sr, ons


def classify(tok):
    """Punctuation class of the boundary FOLLOWING this token."""
    t = tok.strip()
    if re.search(r"[.!?]$", t):
        return "period"
    if t.endswith(","):
        return "comma"
    if re.search(r"[;:]$", t):
        return "semicolon"
    return "none"


def assign(pauses, marks, labels):
    """Attach each pause to the boundary index it falls in. `marks` are the
    boundary times; a pause belongs to the last mark at or before it."""
    per = {}
    for a, b in pauses:
        k = None
        for i, m in enumerate(marks):
            if m <= a + 1e-9:
                k = i
            else:
                break
        if k is None or k >= len(labels):
            continue
        per.setdefault(k, 0.0)
        per[k] += b - a
    return per


def analyse(stem):
    wp = tp = None
    for d in REF_DIRS:
        if (d / f"{stem}.crs.words.json").exists():
            wp = d / f"{stem}.crs.words.json"
            tp = d / f"{stem}.crs.txt"
    if not wp:
        print(f"{stem}: run crs_realign.py first")
        return
    words = json.loads(wp.read_text())
    text = tp.read_text(encoding="utf-8")

    xs, srs = sf.read(str(wp.parent / f"{stem}.wav"), dtype="float64")
    if xs.ndim > 1:
        xs = xs.mean(1)
    s4_p = silences(xs, srs)
    # S4 boundary marks = each word's END; label = punctuation on that word.
    s4_marks = [w["end"] for w in words]
    s4_lab = [classify(w["word"]) for w in words]
    s4_per = assign(s4_p, s4_marks, s4_lab)

    xo, sro, ons = render(text)
    our_p = silences(xo, sro)
    # Our boundary marks = the NEXT word's onset; a pause before word i+1
    # belongs to boundary i. Onsets may outnumber tokens (numbers expand), so
    # walk tokens and consume onsets proportionally.
    n = min(len(ons) - 1, len(words) - 1)
    our_marks = [ons[i] for i in range(n)]
    our_per = assign(our_p, our_marks, s4_lab[:n])

    print(f"\n===== {stem} =====")
    print(f"  S4 detected {len(s4_p)} silences totalling "
          f"{sum(b-a for a,b in s4_p):.2f}s over {len(xs)/srs:.1f}s")
    print(f"  ours        {len(our_p)} silences totalling "
          f"{sum(b-a for a,b in our_p):.2f}s over {len(xo)/sro:.1f}s")

    print(f"\n  {'class':10s} {'n':>4s} {'S4 mean':>9s} {'ours mean':>10s} "
          f"{'delta':>8s} {'S4 total':>9s} {'our total':>10s}")
    print("  " + "-" * 70)
    for cls in ("period", "comma", "semicolon", "none"):
        idx = [i for i, l in enumerate(s4_lab[:n]) if l == cls]
        if not idx:
            continue
        a = np.array([s4_per.get(i, 0.0) for i in idx])
        b = np.array([our_per.get(i, 0.0) for i in idx])
        print(f"  {cls:10s} {len(idx):4d} {a.mean()*1000:8.0f}ms "
              f"{b.mean()*1000:9.0f}ms {(a.mean()-b.mean())*1000:+7.0f}ms "
              f"{a.sum():8.2f}s {b.sum():9.2f}s")

    tot_a = sum(s4_per.values())
    tot_b = sum(our_per.values())
    print(f"\n  assigned pause time: S4 {tot_a:.2f}s, ours {tot_b:.2f}s, "
          f"S4 has {tot_a-tot_b:+.2f}s more")
    print("  (a positive comma delta is the affected-areas residual: five "
          "commas in one sentence)")


def main():
    stems = sys.argv[1:] or ["NWS_Warning", "INDHWONW1"]
    for s in stems:
        analyse(s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
