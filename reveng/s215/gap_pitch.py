"""Pitch of 2.1.5's own audio through one phrase, half-phone by half-phone, next to the stored pitch of the units the
selector and stock 3.0.5 chose. Where 2.1.5's unit is known its stored pitch is printed too, which calibrates the
measurement (clip pitch x the clip's speed factor should equal the stored pitch).
Half-phone times: the decode's own where it is confident; in between, the stretch between two confident half-phones
is split evenly.
  source tom_env.sh; python gap_pitch.py PICKS.json STEM "words of the phrase" """
import json
import sys
from pathlib import Path

import numpy as np
import parselmouth

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

from break_forms import parse  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import DENSE, FE, VD  # noqa: E402

WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")


def main():
    picks = json.loads(Path(sys.argv[1]).read_text())
    stem, phrase = sys.argv[2], sys.argv[3].lower().split()
    words, _ = parse(FE / f"{stem}.fe")
    names = [w[0] for w in words]
    hit = next(i for i in range(len(names)) if names[i:i + len(phrase)] == phrase)
    vo = Voice(VD)
    _, du, _, _ = voicedb.units()
    d = json.loads((DENSE / f"{stem}.json").read_text())
    rho = float(d.get("rho", 1.0))
    pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
    model, stock = ({int(k): v for k, v in picks[stem][x].items()} for x in ("model", "stock"))
    snd = parselmouth.Sound(str(WAV / f"{stem}.wav"))
    sr = snd.sampling_frequency
    pitch = snd.to_pitch_ac(time_step=0.005, pitch_floor=60, pitch_ceiling=300)
    f0 = pitch.selected_array["frequency"]
    tt = pitch.xs()
    lo, hi = 2 * words[hit][4], 2 * (words[hit + len(phrase) - 1][4] + len(words[hit + len(phrase) - 1][1]))
    sure = [s for s in sorted(pos) if pos[s]["conf"] >= 1.0]
    t0 = {}
    for s in sure:
        t0[s] = pos[s]["start"] / 8000.0
        t0[s + 1] = (pos[s]["start"] + du[pos[s]["unit"]] * pos[s].get("rho", rho)) / 8000.0 if (s + 1) not in sure else t0.get(s + 1)
    for s in sure:
        t0[s] = pos[s]["start"] / 8000.0
    known = sorted(k for k in t0 if t0[k] is not None)
    for a, b in zip(known[:-1], known[1:]):
        for k in range(a + 1, b):
            t0[k] = t0[a] + (t0[b] - t0[a]) * (k - a) / (b - a)

    def hz(a, b):
        m = (tt >= a) & (tt < b) & (f0 > 0)
        return float(np.median(f0[m])) if m.sum() >= 2 else 0.0

    pcm = voicedb.tom8_pcm()
    st_, _, _, _ = voicedb.units()

    def unit_hz(u):
        """pitch of the unit's own stored audio, same tracker"""
        if u < 0:
            return -1
        a, n_ = int(st_[u]), int(du[u])
        pad = 400
        seg = pcm[max(a - pad, 0):a + n_ + pad].astype(np.float64)
        p = parselmouth.Sound(seg, 8000.0).to_pitch_ac(time_step=0.005, pitch_floor=60, pitch_ceiling=300)
        f, x = p.selected_array["frequency"], p.xs()
        off = (a - max(a - pad, 0)) / 8000.0
        m = (x >= off) & (x < off + n_ / 8000.0) & (f > 0)
        return float(np.median(f[m])) if m.sum() >= 2 else 0.0

    print(f"{stem}: clip speed factor {rho}; pitch in Hz measured from audio, 0 = unvoiced; '*' = 2.1.5's unit known (measured from the unit's own audio)")
    print(f"{'word':10} {'sound':5} {'2.1.5 audio':>12} {'2.1.5 unit':>11} {'selector':>9} {'stock':>6}   time s")
    for w, ph, _, _, p0 in words[hit:hit + len(phrase)]:
        for i, name in enumerate(ph):
            for h in (0, 1):
                s = 2 * (p0 + i) + h
                if s not in t0 or (s + 1) not in t0 or not lo <= s < hi:
                    continue
                q = pos.get(s)
                ok = q is not None and q["conf"] >= 1.0
                g = int(unit_hz(q["unit"])) if ok else -1
                m, k = model.get(s, -1), stock.get(s, -1)
                print(f"{w if i == 0 and h == 0 else '':10} {name:4}{h} {hz(t0[s], t0[s + 1]):12.0f} {str(g) + '*' if ok else '.':>11} "
                      f"{unit_hz(m):9.0f} {unit_hz(k):6.0f}   {t0[s]:.2f}")


if __name__ == "__main__":
    main()
