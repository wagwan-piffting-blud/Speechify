"""Map S4's prosody against what our FE predicts.

Our FE emits ToBI directly in its tagged stream: `H*` pitch accents on
stressed syllables and boundary tones like `L-L%`. So we can ask, per word:
does S4's audio actually accent the words our FE says it accents?

Method
  1. parse the FE tagged output -> per-word {accented, btone, stress}
  2. extract F0 from the reference (pyworld harvest + stonemask)
  3. per word, prominence = max F0 in the word minus a local baseline
     (median F0 over a +/-1.5 s window), in semitones
  4. call a word accented if prominence exceeds a threshold

CONTROL (mandatory): run the identical detector on OUR OWN render, where the
ToBI labels are known exactly because our FE produced them. If the detector
cannot recover our own accents it cannot measure S4's, and the comparison is
void.

    /home/wags/.venvs/speechify/bin/python tobi_map.py
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
SR = 8000

WORD_RE = re.compile(r"<(\S+)\s+\(\?d,\d+\)\s+([a-z]+),(\d+)\s+\[(.*?)\]\s*>")


def fe_tobi(text):
    """[(word, accented, btone, pos)] from the FE's own tagged output."""
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_")]:
        env.pop(k, None)
    env["SPFY_ETAGS_DUMP"] = "1"
    r = subprocess.run([EXE, str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                        str(TOM / "tom.vcf"), text, r"/home/wags/ctmp/_tobi.wav"],
                       capture_output=True, text=True, env=env, check=False)
    tagged = ""
    for line in r.stderr.splitlines():
        if "tagged output" in line:
            tagged = line.split(":", 1)[1]
    out = []
    for m in WORD_RE.finditer(tagged):
        word, pos, _pstress, body = m.groups()
        acc = "H*" in body or "L*" in body
        bt = ""
        mb = re.search(r"(L-L%|H-H%|L-H%|H-L%|L-|H-)", body)
        if mb:
            bt = mb.group(1)
        out.append({"word": word, "acc": bool(acc), "btone": bt, "pos": pos})
    return out


def load8(p):
    x, sr = sf.read(str(p), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    if sr != SR:
        g = np.gcd(sr, SR)
        x = signal.resample_poly(x, SR // g, sr // g)
    return x


def f0_of(x):
    import pyworld as pw
    f0, t = pw.harvest(x, SR, f0_floor=60.0, f0_ceil=340.0, frame_period=5.0)
    f0 = pw.stonemask(x, f0, t, SR)
    return f0, t


def prominence(f0, t, w0, w1, half=1.5):
    """Semitones from the local baseline to this word's F0 peak."""
    m = (t >= w0) & (t < w1) & (f0 > 0)
    if m.sum() < 3:
        return None, None
    pk = float(np.percentile(f0[m], 90))
    b = (t >= w0 - half) & (t < w1 + half) & (f0 > 0)
    if b.sum() < 10:
        return None, None
    base = float(np.median(f0[b]))
    if base <= 0 or pk <= 0:
        return None, None
    return 12.0 * np.log2(pk / base), pk


def score(words_t, f0, t, labels, thr):
    """words_t: [(word, start, end)] aligned 1:1 with labels."""
    rows = []
    for (w, a, b), lab in zip(words_t, labels):
        pr, pk = prominence(f0, t, a, b)
        if pr is None:
            continue
        rows.append({"word": w, "pred": lab["acc"], "prom": pr, "pk": pk,
                     "meas": pr > thr, "btone": lab["btone"]})
    return rows


def report(name, rows):
    if not rows:
        print(f"{name}: no scorable words")
        return None
    tp = sum(1 for r in rows if r["pred"] and r["meas"])
    fp = sum(1 for r in rows if not r["pred"] and r["meas"])
    fn = sum(1 for r in rows if r["pred"] and not r["meas"])
    tn = sum(1 for r in rows if not r["pred"] and not r["meas"])
    acc = 100.0 * (tp + tn) / len(rows)
    pa = [r["prom"] for r in rows if r["pred"]]
    pu = [r["prom"] for r in rows if not r["pred"]]
    print(f"{name}: n={len(rows)}  agree {acc:.1f}%  "
          f"(TP {tp} TN {tn} FP {fp} FN {fn})")
    if pa and pu:
        print(f"    mean prominence: FE-accented {np.mean(pa):+.2f} st, "
              f"FE-unaccented {np.mean(pu):+.2f} st, "
              f"separation {np.mean(pa)-np.mean(pu):+.2f} st")
    return acc


def main():
    thr = 1.0
    print("=" * 74)
    print("CONTROL — detector on OUR OWN render (labels known exactly)")
    print("=" * 74)
    words = json.loads(Path(r"/home/wags/ctmp/extra_refs/doppler_radar.words.json")
                       .read_text())
    text = " ".join(w["word"] for w in words)
    lab = fe_tobi(text)
    print(f"FE tagged {len(lab)} words; transcript has {len(words)}")
    n = min(len(lab), len(words))

    wev = Path(r"/home/wags/ctmp/_tobi.wev")
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_")]:
        env.pop(k, None)
    env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    subprocess.run([EXE, str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                    str(TOM / "tom.vcf"), text, r"/home/wags/ctmp/_tobi_ours.wav"],
                   capture_output=True, env=env, check=False)
    ours = load8(Path(r"/home/wags/ctmp/_tobi_ours.wav"))
    f0o, to = f0_of(ours)
    onsets = [int(l.split()[0]) / SR for l in wev.read_text().splitlines()
              if l.split()]
    wt_ours = []
    for i in range(min(len(onsets), n)):
        e = onsets[i + 1] if i + 1 < len(onsets) else len(ours) / SR
        wt_ours.append((lab[i]["word"], onsets[i], e))
    r_ours = score(wt_ours, f0o, to, lab[:len(wt_ours)], thr)
    ctl = report("  our render", r_ours)

    print()
    print("=" * 74)
    print("S4 REFERENCES — same detector, same FE predictions")
    print("=" * 74)
    for nm, wav, wj in (
            ("doppler_radar", r"/home/wags/ctmp/extra_refs/doppler_radar.wav",
             r"/home/wags/ctmp/extra_refs/doppler_radar.words.json"),
            ("NWS_Warning", r"/home/wags/ctmp/extra_refs/NWS_Warning.wav",
             r"/home/wags/ctmp/extra_refs/NWS_Warning.words.json")):
        ww = json.loads(Path(wj).read_text())
        tx = " ".join(w["word"] for w in ww)
        lb = fe_tobi(tx)
        k = min(len(lb), len(ww))
        x = load8(Path(wav))
        f0r, tr = f0_of(x)
        wt = [(ww[i]["word"], ww[i]["start"], ww[i]["end"]) for i in range(k)]
        rows = score(wt, f0r, tr, lb[:k], thr)
        report(f"  {nm}", rows)
        if nm == "doppler_radar" and rows:
            print(f"\n    {'word':14s} {'FE':>5s} {'prom st':>8s} {'meas':>5s}")
            for r in rows:
                flag = "" if r["pred"] == r["meas"] else "   <-- differ"
                print(f"    {r['word']:14s} {'H*' if r['pred'] else '-':>5s} "
                      f"{r['prom']:+8.2f} {'acc' if r['meas'] else '-':>5s}"
                      f"{flag}")
    if ctl is not None and ctl < 70:
        print("\nCONTROL FAILED — the detector cannot recover our own known")
        print("accents, so nothing above is interpretable.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
