"""Per word of a text rendered in 2.1.5 mode: the units chosen, where the recording changes, and the pitch the model
ASKED for (learned target) next to the pitch of the units it CHOSE (stored values, as the selector sees them). Tells a
word that is low because its target is low from one that is low because the chosen units miss the target.
  python word_pitch.py SYNTH OUT_DIR TEXT_FILE VOICE_ARG [VOICE_ARG ...] [--model M.s215] [--words w1,w2]
     VOICE_ARGs as given to spfy_synth before the text ("tomnoaa --16k", or VIN VDB VCF); SYNTH needs SPFY_S215_DUMP_TG.
  -> OUT_DIR/<text name>.wav, <text name>.words.txt / .words.json (every word), and the listed words (or the flagged
     ones) printed.
Pitch is in the voice's stored steps (Tom: one step is about 0.7 semitone); "-" = unvoiced."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def steps(st):
    return 100.0 * 2.0 ** (st / 12.0)


def main():
    synth, out, text_f = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    rest = sys.argv[4:]
    for o in ("--model", "--words"):
        if o in rest:
            k = rest.index(o)
            del rest[k:k + 2]
    model, only = arg("--model", ""), [w for w in arg("--words", "").lower().split(",") if w]
    out.mkdir(parents=True, exist_ok=True)
    text = " ".join(text_f.read_text().split())
    tgf = out / f"{text_f.stem}.tg.tmp"
    if tgf.exists():
        tgf.unlink()
    # the selector experiment switches (SPFY_S215_WF, SPFY_S215_F0_GAIN) are passed on; every other SPFY_ variable is dropped
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_") or k in ("SPFY_S215_WF", "SPFY_S215_WF_FREE", "SPFY_S215_WLOW", "SPFY_S215_WLOW_FREE", "SPFY_S215_WLOW_END", "SPFY_S215_WLOW_VOICED", "SPFY_S215_F0_GAIN", "SPFY_S215_W", "SPFY_S215_DUMP_CANDS")}
    env["SPFY_S215_DUMP_TG"] = str(tgf)
    if model:
        env["SPFY_S215_MODEL"] = model
    r = subprocess.run([synth, "--no-update-check", *rest, text, str(out / f"{text_f.stem}.wav")], capture_output=True, text=True, env=env,
                       cwd="/home/wags/Documents/Speechify")
    if not tgf.exists():
        print(r.stderr[-1500:])
        return
    blocks, cur = [], []
    for ln in tgf.read_text().splitlines():
        v = ln.split()
        if v[0] == "0" and cur:
            blocks.append(cur)
            cur = []
        cur.append([int(v[1])] + [float(x) for x in v[2:]])
    blocks.append(cur)
    tgf.unlink()
    tagged = []
    for ln in r.stderr.splitlines():
        if "tagged" in ln and "<" in ln:
            t = ln.split("):", 1)[1] if "):" in ln else ln
            if not tagged or tagged[-1] != t:
                tagged.append(t)
    rows, used = [], set()
    for b in blocks:
        t = next((t for k, t in enumerate(tagged) if k not in used and 2 * sum(x.count("(p") for x in re.findall(r"<[^>]*>", t)) == len(b)), None)
        if t is None:
            print(f"a stretch of {len(b)} half-phones matches no front-end line; skipped")
            continue
        used.add(tagged.index(t))
        s = 0
        for tok in re.findall(r"<[^>]*>", t):
            ph = re.findall(r"([a-z]+)\(p", tok)
            a = np.array(b[s:s + 2 * len(ph)])
            rows.append((tok[1:].split()[0], ph, a, bool(s) and b[s][0] == b[s - 1][0] + 1))
            s += 2 * len(ph)
    # pitch middle: target a[:, 3], chosen unit a[:, 4]; voiced target a[:, 7]
    allv = np.concatenate([steps(a[:, 4])[(a[:, 4] != 0)] for _, _, a, _ in rows])
    med = float(np.median(allv))
    lines, flagged, table = [], [], []
    for k, (w, ph, a, joined) in enumerate(rows):
        u = a[:, 0].astype(int)
        cuts = int(np.sum(u[1:] != u[:-1] + 1))
        vt, vu = a[:, 3] != 0, a[:, 4] != 0
        tm = steps(a[vt, 3]).mean() if vt.any() else np.nan
        um = steps(a[vu, 4]).mean() if vu.any() else np.nan
        ue = steps(a[a[:, 6] != 0, 6][-1]) if (a[:, 6] != 0).any() else np.nan
        te = steps(a[a[:, 5] != 0, 5][-1]) if (a[:, 5] != 0).any() else np.nan
        # a[:, 7] = how sure the model is the half-phone is voiced, a[:, 8] = whether the chosen unit is
        low = [h for h in range(len(u)) if a[h, 7] > 0.8 and vt[h] and (a[h, 8] < 0.5 or not vu[h] or steps(a[h, 4]) < steps(a[h, 3]) - 5)]
        vv = (a[:, 7] > 0.5) & vt & vu
        tm = steps(a[vv, 3]).mean() if vv.any() else np.nan
        um = steps(a[vv, 4]).mean() if vv.any() else np.nan
        table.append({"w": w.lower(), "ph": ph, "asked": float(tm), "chosen": float(um), "asked_end": float(te), "chosen_end": float(ue),
                      "cuts": cuts, "cut_before": bool(k and not joined), "units": [int(x) for x in u],
                      "hp": [[round(float(v), 3) for v in r_[1:]] for r_ in a]})
        runs = []
        for h, x in enumerate(u):
            if h and x == u[h - 1] + 1:
                runs[-1][1] = x
            else:
                runs.append([x, x])
        ln = (f"{k:4d} {w:16s} {' '.join(ph):26s} asked {tm:6.1f}  chosen {um:6.1f}  ({um - tm:+5.1f}; vs text median {um - med:+5.1f})  "
              f"last voiced: asked {te:6.1f} chosen {ue:6.1f}   cuts inside {cuts}{'' if joined or not k else ' +1 before'}   "
              f"units {' '.join(f'{p}..{q}' if q != p else str(p) for p, q in runs)}" + (f"   half-phones well under target: {low}" if low else ""))
        lines.append(ln)
        if (only and w.lower() in only) or (not only and (um - tm < -4 or len(low) >= 2)):
            flagged.append(ln)
    (out / f"{text_f.stem}.words.json").write_text(json.dumps(table))
    (out / f"{text_f.stem}.words.txt").write_text(f"text median of the chosen units' pitch: {med:.1f}\n" + "\n".join(lines) + "\n")
    print(f"{text_f.stem}: {len(rows)} words, median chosen pitch {med:.1f}; {out / (text_f.stem + '.words.txt')}")
    print("\n".join(flagged))


if __name__ == "__main__":
    main()
