"""How close does the selector SOUND to 2.1.5, measured on the audio itself rather than on unit numbers?
Every test clip is rendered twice by butting units together (the selector's choices, stock 3.0.5's choices) and both
are compared with the original NOAA audio word by word:
  spectrum   mel-cepstral distortion in dB along the best time alignment inside the word
  pitch      median pitch difference in semitones, and the pitch contour's error along that alignment
  timing     word length difference in ms
Words are split by whether the render used exactly 2.1.5's units for the word: those words are THE SAME AUDIO (only
the web clip's mp3 coding differs), so their scores are the floor everything else is read against.
Pictures for the first few clips: waveform, spectrogram and pitch of the three versions over the same words.
  MTCUF_DATA=/home/wags/Documents/mtcuf/data python wave_compare.py PICKS.json OUT_DIR [--figs 3] [--procs 20]"""
import json
import multiprocessing as mp
import sys
from pathlib import Path

import librosa
import numpy as np
import parselmouth
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

from gold_repeats import parse_fe  # noqa: E402
from tom_choice import DENSE, FE, arg  # noqa: E402

WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")
SR, HOP = 8000, 40
PICKS = {}
ST = DU = PCM = None


def render(stem, key, pos):
    """-> (audio, {slot: first sample in the render})"""
    pk = {int(k): v for k, v in PICKS[stem][key].items()}
    parts, at, n, prev_end, prev_chunk = [], {}, 0, None, None
    for s in sorted(pos):
        q, u = pos[s], pk.get(s, -1)
        if u < 0:
            continue
        if prev_chunk is not None and q["chunk"] != prev_chunk:
            z = max(0, min(q["start"] - prev_end, 2 * SR))
            parts.append(np.zeros(z, np.float32))
            n += z
        at[s] = n
        x = np.asarray(PCM[ST[u]:ST[u] + DU[u]])
        parts.append(x)
        n += len(x)
        prev_end = q["start"] + (int(DU[q["unit"]]) if 0 <= q["unit"] < len(DU) else 0)
        prev_chunk = q["chunk"]
    return np.concatenate(parts) if parts else np.zeros(1, np.float32), at, pk


def mfcc(x):
    m = librosa.feature.mfcc(y=np.ascontiguousarray(x, np.float32), sr=SR, n_mfcc=13, n_fft=200, hop_length=HOP, n_mels=24, fmin=100, fmax=3800)
    return m[1:]


def pitch(x):
    p = parselmouth.Sound(np.ascontiguousarray(x, np.float64), SR).to_pitch(time_step=HOP / SR, pitch_floor=65, pitch_ceiling=260)
    f = p.selected_array["frequency"]
    t0 = p.xs()[0] if len(f) else 0.0
    out = np.zeros(int(len(x) / HOP) + 1, np.float32)
    idx = np.round((np.arange(len(f)) * HOP / SR + t0) * SR / HOP).astype(int)
    ok = (idx >= 0) & (idx < len(out))
    out[idx[ok]] = f[ok]
    return out


def clip_rows(stem):
    words, npn = parse_fe(FE / f"{stem}.fe")
    d = json.loads((DENSE / f"{stem}.json").read_text())
    if d["n_phones"] != npn:
        return []
    pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
    y, sr = sf.read(WAV / f"{stem}.wav", dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    gold = {int(k): v for k, v in PICKS[stem]["gold"].items()}
    feats = {"orig": (mfcc(y), pitch(y))}
    rend = {}
    for key in ("model", "stock"):
        a, at, pk = render(stem, key, pos)
        rend[key] = (a, at, pk)
        feats[key] = (mfcc(a), pitch(a))
    rows = []
    for w, ph, pid, p0 in words:
        ss = list(range(2 * p0, 2 * (p0 + len(ph))))
        if len(ph) < 3 or any(s not in pos for s in ss) or pos[ss[0]]["chunk"] != pos[ss[-1]]["chunk"]:
            continue
        qa, qb = pos[ss[0]], pos[ss[-1]]
        o0, o1 = qa["start"], qb["start"] + (int(DU[qb["unit"]]) if 0 <= qb["unit"] < len(DU) else 300)
        if o1 - o0 < 400 or o1 > len(y):
            continue
        conf = [s for s in ss if gold.get(s, -1) >= 0]
        for key in ("model", "stock"):
            a, at, pk = rend[key]
            if ss[0] not in at or ss[-1] not in at:
                continue
            r0, r1 = at[ss[0]], at[ss[-1]] + int(DU[pk[ss[-1]]])
            if r1 - r0 < 400:
                continue
            same = len(conf) >= 4 and all(pk.get(s, -1) == gold[s] for s in conf)
            kind = "same units" if same else "different units" if len(conf) >= 4 else "too little known"
            A = feats["orig"][0][:, o0 // HOP:o1 // HOP]
            B = feats[key][0][:, r0 // HOP:r1 // HOP]
            if A.shape[1] < 4 or B.shape[1] < 4:
                continue
            D, wp = librosa.sequence.dtw(X=A, Y=B, metric="euclidean")
            mcd = float(10 / np.log(10) * np.sqrt(2) * D[-1, -1] / len(wp))
            fa = feats["orig"][1][o0 // HOP:o1 // HOP]
            fb = feats[key][1][r0 // HOP:r1 // HOP]
            ia, ib = np.clip(wp[:, 0], 0, len(fa) - 1), np.clip(wp[:, 1], 0, len(fb) - 1)
            v = (fa[ia] > 0) & (fb[ib] > 0)
            st_err = float(np.sqrt(np.mean((12 * np.log2(fa[ia][v] / fb[ib][v])) ** 2))) if v.sum() >= 5 else np.nan
            va, vb = fa[fa > 0], fb[fb > 0]
            med = float(12 * np.log2(np.median(vb) / np.median(va))) if len(va) >= 5 and len(vb) >= 5 else np.nan
            rows.append({"stem": stem, "word": w, "ver": key, "kind": kind, "mcd": mcd, "f0_rmse": st_err, "f0_med": med,
                         "dur_ms": (r1 - r0 - (o1 - o0)) / 8.0, "len_ms": (o1 - o0) / 8.0, "o0": o0, "o1": o1, "r0": r0, "r1": r1})
    return rows


def init(picks_path):
    global ST, DU, PCM
    PICKS.update(json.loads(Path(picks_path).read_text()))
    ST, DU, _, _ = voicedb.units()
    PCM = voicedb.tom8()


def figure(stem, rows, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    d = json.loads((DENSE / f"{stem}.json").read_text())
    pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
    y, _ = sf.read(WAV / f"{stem}.wav", dtype="float32")
    wr = sorted([r for r in rows if r["stem"] == stem and r["ver"] == "model"], key=lambda r: r["o0"])
    if len(wr) < 8:
        return
    # the first stretch of about 5 s that starts at a word
    w0 = wr[min(4, len(wr) - 1)]
    span = [r for r in wr if w0["o0"] <= r["o0"] <= w0["o0"] + 5 * SR]
    stock = {(r["o0"]): r for r in rows if r["stem"] == stem and r["ver"] == "stock"}
    aud = {"2.1.5 (NOAA original)": (y, [(r["o0"], r["o1"], r["word"], "k") for r in span])}
    for key, name in (("model", "selector, no pins"), ("stock", "stock 3.0.5 units, no pins")):
        a, at, pk = render(stem, key, pos)
        rr = span if key == "model" else [stock[r["o0"]] for r in span if r["o0"] in stock]
        aud[name] = (a, [(r["r0"], r["r1"], r["word"], {"same units": "tab:green", "different units": "tab:red"}.get(r["kind"], "gray")) for r in rr])
    fig, ax = plt.subplots(7, 1, figsize=(15, 13), gridspec_kw={"height_ratios": [1, 1.6, 1, 1.6, 1, 1.6, 1.8]})
    for i, (name, (a, marks)) in enumerate(aud.items()):
        t0, t1 = marks[0][0], marks[-1][1]
        seg = a[t0:t1]
        tt = np.arange(len(seg)) / SR
        ax[2 * i].plot(tt, 0.8 * seg / max(float(np.abs(seg).max()), 1e-6), lw=0.4, color="k")
        ax[2 * i].set_xlim(0, len(seg) / SR)
        ax[2 * i].set_ylim(-1.0, 1.25)
        ax[2 * i].set_yticks([])
        ax[2 * i].set_title(name + ("" if i == 0 else "   (green = exactly 2.1.5's units for the word, red = other units, grey = 2.1.5's units not known)"), loc="left", fontsize=10)
        S = librosa.amplitude_to_db(np.abs(librosa.stft(seg, n_fft=256, hop_length=32)), ref=np.max)
        ax[2 * i + 1].imshow(S, origin="lower", aspect="auto", extent=[0, len(seg) / SR, 0, SR / 2], cmap="magma", vmin=-70, vmax=0)
        ax[2 * i + 1].set_ylabel("Hz")
        for a0, a1, w, col in marks:
            for axx in (ax[2 * i], ax[2 * i + 1]):
                axx.axvline((a0 - t0) / SR, color="w" if axx is ax[2 * i + 1] else "0.6", lw=0.5)
            ax[2 * i].axvspan((a0 - t0) / SR, (a1 - t0) / SR, ymin=0, ymax=0.08, color=col)
            ax[2 * i].text((a0 - t0) / SR + 0.005, 1.0, w, fontsize=8, color="k" if col == "k" else col)
    # pitch, each word stretched onto the original's time
    axp = ax[6]
    for name, col in (("2.1.5 (NOAA original)", "k"), ("selector, no pins", "tab:blue"), ("stock 3.0.5 units, no pins", "tab:orange")):
        a, marks = aud[name]
        f = pitch(a)
        base = aud["2.1.5 (NOAA original)"][1]
        for (a0, a1, _, _), (b0, b1, _, _) in zip(marks, base[:len(marks)]):
            ff = f[a0 // HOP:a1 // HOP]
            if len(ff) < 2:
                continue
            x = np.linspace((b0 - base[0][0]) / SR, (b1 - base[0][0]) / SR, len(ff))
            ff = np.where(ff > 0, ff, np.nan)
            axp.plot(x, ff, color=col, lw=1.6 if col == "k" else 1.0, label=name if (a0, a1) == marks[0][:2] else None)
    axp.set_xlim(0, (base[-1][1] - base[0][0]) / SR)
    axp.set_ylim(70, 170)
    axp.set_ylabel("pitch, Hz")
    axp.set_xlabel("seconds (each word placed on the original's timing)")
    axp.legend(loc="upper right", fontsize=8, ncol=3)
    axp.set_title("pitch of the three versions, word by word", loc="left", fontsize=10)
    fig.tight_layout()
    fig.savefig(out / f"{stem}_compare.png", dpi=110)
    plt.close(fig)


def main():
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    init(sys.argv[1])
    stems = sorted(PICKS)
    if "--figs-only" in sys.argv:
        rows = json.loads((out / "wave_compare.json").read_text())
    else:
        with mp.get_context("fork").Pool(int(arg("--procs", 20))) as p:
            rows = [r for rs in p.map(clip_rows, stems, chunksize=1) for r in rs]
        (out / "wave_compare.json").write_text(json.dumps(rows))
    print(f"{len(stems)} test clips, {sum(r['ver'] == 'model' for r in rows)} words of 3+ sounds compared with the original\n")
    print(f"{'':44} {'words':>6} {'spectrum dB':>12} {'pitch contour':>14} {'pitch level':>12} {'length':>10}")
    print(f"{'':44} {'':>6} {'(median)':>12} {'error, semit.':>14} {'|shift| semit.':>12} {'|diff| ms':>10}")
    for ver, name in (("model", "selector"), ("stock", "stock 3.0.5")):
        for kind in ("same units", "different units", "too little known"):
            rr = [r for r in rows if r["ver"] == ver and r["kind"] == kind]
            if not rr:
                continue
            g = lambda k, f=np.nanmedian: float(f([abs(r[k]) for r in rr]))  # noqa: E731
            print(f"{name + ', ' + kind:44} {len(rr):6d} {g('mcd'):12.2f} {g('f0_rmse'):14.2f} {g('f0_med'):12.2f} {g('dur_ms'):10.1f}")
        rr = [r for r in rows if r["ver"] == ver]
        g = lambda k, f=np.nanmedian: float(f([abs(r[k]) for r in rr]))  # noqa: E731
        print(f"{name + ', ALL words':44} {len(rr):6d} {g('mcd'):12.2f} {g('f0_rmse'):14.2f} {g('f0_med'):12.2f} {g('dur_ms'):10.1f}\n")
    floor = np.array([r["mcd"] for r in rows if r["kind"] == "same units"])
    fl_f0 = np.array([r["f0_rmse"] for r in rows if r["kind"] == "same units" and r["f0_rmse"] == r["f0_rmse"]])
    if len(floor) > 50:
        t_m, t_f = float(np.percentile(floor, 90)), float(np.percentile(fl_f0, 90))
        print(f"'indistinguishable from the same audio' = within what 90% of same-unit words score: spectrum <= {t_m:.2f} dB and pitch contour <= {t_f:.2f} semitones")
        for ver, name in (("model", "selector"), ("stock", "stock 3.0.5")):
            for kind in ("different units", "ALL"):
                rr = [r for r in rows if r["ver"] == ver and (kind == "ALL" or r["kind"] == kind)]
                ok = [r["mcd"] <= t_m and (r["f0_rmse"] != r["f0_rmse"] or r["f0_rmse"] <= t_f) for r in rr]
                print(f"   {name}, {kind + ' words' if kind == 'ALL' else 'words with ' + kind}: inside that range {100 * np.mean(ok):.1f}% of {len(rr)}")
        for ver, name in (("model", "selector"), ("stock", "stock 3.0.5")):
            rr = [r for r in rows if r["ver"] == ver and r["kind"] == "different units"]
            far = [r for r in rr if r["f0_rmse"] == r["f0_rmse"] and r["f0_rmse"] > 2.0]
            print(f"   {name}, words with different units whose pitch contour is off by more than 2 semitones: {100 * len(far) / max(len(rr), 1):.1f}%")
    drawn = 0
    for stem in stems:
        if drawn >= int(arg("--figs", 3)):
            break
        if (out / f"{stem}_2_selector.wav").exists():
            figure(stem, rows, out)
            drawn += 1
    print("pictures: " + ", ".join(str(p) for p in sorted(out.glob("*_compare.png"))))


if __name__ == "__main__":
    main()
