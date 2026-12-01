"""Second, sharper pass of gap_in_scansoft.py. One template per gap, the whole restored stretch:
   600 ms of retail audio before the gap + the gap itself (the audio recovered from the NOAA clips; left out of the
   score when there is none) + 600 ms of retail audio after it,
searched as ONE piece over each inventory. A high score then says all of it at once: both sides are there AND they
are the gap's length apart AND what lies between is the audio 2.1.5 played. At the place found, the three parts are
also scored separately.
  control +  200 random retail stretches of 1.2 s: what share of retail Tom is in the inventory at all
  control -  every template played backwards (same spectrum, cannot match): the highest of these + 0.05 = the bar
  MTCUF_DATA=/home/wags/Documents/mtcuf/data python gap_in_scansoft2.py OUT_DIR"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import paths, voicedb  # noqa: E402

from gap_in_scansoft import CLIPS, DEV, INV, P0, PIECE, band, inventory  # noqa: E402

S = 4800
C = 1 << 22


def search(inv, temps, masks):
    """Best masked NCC of each template over the inventory -> [(ncc, pos)]."""
    lmax = max(len(t) for t in temps)
    T = torch.zeros((len(temps), lmax), device=DEV)
    M = torch.zeros((len(temps), lmax), device=DEV)
    for k, (t, m) in enumerate(zip(temps, masks)):
        T[k, :len(t)] = torch.tensor(t * m, device=DEV)
        M[k, :len(t)] = torch.tensor(m, device=DEV)
    et = (T ** 2).sum(1)
    best = [(0.0, 0)] * len(temps)
    for a in range(0, len(inv) - lmax, C - lmax):
        x = torch.tensor(np.asarray(inv[a:a + C]), device=DEV)
        m = len(x)
        if m < C:
            x = torch.nn.functional.pad(x, (0, C - m))
        X, X2 = torch.fft.rfft(x), torch.fft.rfft(x * x)
        for b in range(0, len(temps), 12):
            Ft = torch.fft.rfft(torch.nn.functional.pad(T[b:b + 12], (0, C - lmax)))
            Fm = torch.fft.rfft(torch.nn.functional.pad(M[b:b + 12], (0, C - lmax)))
            cc = torch.fft.irfft(X[None] * Ft.conj(), n=C)[:, :C - lmax]
            e = torch.fft.irfft(X2[None] * Fm.conj(), n=C)[:, :C - lmax].clamp(min=0)
            ncc = cc / torch.sqrt(e * et[b:b + 12, None] + 1e-9)
            ncc = torch.where(e > 1e-3 * e.median(dim=1, keepdim=True).values, ncc, torch.zeros_like(ncc))
            ncc[:, max(m - lmax, 0):] = 0
            v, i = ncc.max(1)
            for k in range(len(v)):
                if float(v[k]) > best[b + k][0]:
                    best[b + k] = (float(v[k]), a + int(i[k]))
    return best


def part(inv, pos, t):
    seg = np.asarray(inv[pos:pos + len(t)], np.float32)
    if len(seg) < len(t) or len(t) < 80:
        return None
    return float((seg * t).sum() / np.sqrt((seg ** 2).sum() * (t ** 2).sum() + 1e-12))


def main():
    out = Path(sys.argv[1])
    st, du, _, _ = voicedb.units()
    st, du = st.astype(np.int64), du.astype(np.int64)
    tom = np.memmap(paths.TOM8, np.float32, "r")
    rng = np.random.default_rng(2)
    gaps = json.loads((P0 / "p0.json").read_text())
    NC = 200
    temps, masks = [], []
    while len(temps) < NC:
        a = int(rng.integers(8000, len(tom) - 4 * S))
        if np.sqrt(np.mean(np.asarray(tom[a:a + 2 * S]) ** 2)) > 0.04:
            temps.append(band(np.asarray(tom[a - 800:a + 2 * S + 800]))[800:-800])
            masks.append(np.ones(2 * S, np.float32))
    spans = []
    for g in gaps:
        u = g["unit"]
        e, s, h = int(st[u] + du[u]), int(st[u + 1]), int(g["hole"])
        f = P0 / f"{g['rec']}_{g['unit']}.npy"
        mid = np.load(f).astype(np.float32) / 32768.0 if f.exists() else None
        have = mid is not None and len(mid) == h
        raw = np.r_[np.asarray(tom[e - S - 800:e]), mid if have else np.zeros(h, np.float32), np.asarray(tom[s:s + S + 800])]
        if have:
            t = band(raw)[800:-800]
        else:
            t = np.r_[band(np.asarray(tom[e - S - 800:e + 160]))[800:-160], np.zeros(h, np.float32),
                      band(np.asarray(tom[s - 160:s + S + 800]))[160:-800]]
        mk = np.ones(len(t), np.float32)
        if not have:
            mk[S:S + h] = 0
        temps.append(t.astype(np.float32))
        masks.append(mk)
        spans.append((S, h, have))
    piece = json.loads(PIECE.read_text())
    clip, _ = sf.read(str(CLIPS / f"{piece['ref_stem']}.wav"), dtype="float32")
    pa, plen = int(piece["a"]), int(piece["ms"] * 8)
    temps.append(band(clip[pa - 800:pa + plen + 800])[800:-800])
    masks.append(np.ones(plen, np.float32))
    n = len(temps)
    temps += [t[::-1].copy() for t in temps]
    masks += [m[::-1].copy() for m in masks]
    report = {}
    for name in INV:
        inv = inventory(name, out)
        r = search(inv, temps, masks)
        fwd, back = r[:n], r[n:]
        bar = max(v for v, _ in back) + 0.05
        cp = [v for v, _ in fwd[:NC]]
        print(f"\n== {name}: {len(inv) / 8000 / 3600:.2f} h")
        print(f"   control -: backwards templates reach {bar - 0.05:.3f} at most (median {np.median([v for v, _ in back]):.3f}) -> the bar is {bar:.3f}")
        print(f"   control +: {sum(v >= bar for v in cp)} of {NC} random retail stretches of 1.2 s are in this inventory "
              f"({100 * np.mean(np.array(cp) >= bar):.0f}%); score of those median {np.median([v for v in cp if v >= bar] or [0]):.3f}; "
              f"all {NC}: 25/50/75% = {np.percentile(cp, 25):.2f} {np.median(cp):.2f} {np.percentile(cp, 75):.2f}")
        (out / name).mkdir(exist_ok=True)
        x22 = None
        rows = []
        for k, g in enumerate(gaps):
            v, p = fwd[NC + k]
            s_, h, have = spans[k]
            t = temps[NC + k]
            row = {"rec": g["rec"], "unit": g["unit"], "text": g["text"], "gap_ms": h / 8, "restore_status": g["status"][:60],
                   "clip_audio": have, "score": round(v, 3), "backwards": round(back[NC + k][0], 3), "found": v >= bar}
            if v >= bar:
                row["left"], row["right"] = part(inv, p, t[:s_]), part(inv, p + s_ + h, t[s_ + h:])
                row["gap"] = part(inv, p + s_, t[s_:s_ + h]) if have else None
                row["at_s"] = (p + s_) / 8000.0
                if x22 is None:
                    x22, _ = sf.read(INV[name], dtype="float32")
                a22, b22 = int((p + s_) * 441 / 160), int((p + s_ + h) * 441 / 160)
                sf.write(out / name / f"{g['rec']}_{g['unit']}.wav", x22[max(a22 - 13230, 0):b22 + 13230], 22050, subtype="PCM_16")
                sf.write(out / name / f"{g['rec']}_{g['unit']}_gap_only.wav", x22[a22:b22], 22050, subtype="PCM_16")
            rows.append(row)
        hit = [x for x in rows if x["found"]]
        print(f"   gaps found: {len(hit)} of {len(gaps)} ({sum(x['restore_status'].startswith('ok') for x in hit)} of the 27 already restored, "
              f"{sum(not x['restore_status'].startswith('ok') for x in hit)} of the 27 refused)")
        for x in sorted(rows, key=lambda x: -x["score"]):
            tag = "FOUND" if x["found"] else "     "
            parts = (f"  left {x['left']:.2f}  gap {'%.2f' % x['gap'] if x.get('gap') is not None else ' -- '}  right {x['right']:.2f}" if x["found"] else "")
            print(f"      {tag} {x['rec']:16s} unit {x['unit']:6d} '{x['text']}' {x['gap_ms']:6.1f} ms  score {x['score']:.2f} (backwards {x['backwards']:.2f}){parts}"
                  f"  [{'restored' if x['restore_status'].startswith('ok') else 'refused'}]")
        pv, pp = fwd[NC + len(gaps)]
        print(f"   'radar in-' piece ({piece['ms']} ms of NOAA clip audio): score {pv:.3f}, backwards {back[NC + len(gaps)][0]:.3f} -> {'FOUND' if pv >= bar else 'not found'}")
        if pv >= bar:
            if x22 is None:
                x22, _ = sf.read(INV[name], dtype="float32")
            a22 = int(pp * 441 / 160)
            sf.write(out / name / "new_radar_in.wav", x22[max(a22 - 13230, 0):a22 + int(plen * 441 / 160) + 13230], 22050, subtype="PCM_16")
        report[name] = {"bar": bar, "controls_found": int(sum(v >= bar for v in cp)), "controls": NC, "gaps": rows,
                        "piece": {"score": pv, "found": bool(pv >= bar), "at_s": pp / 8000.0}}
    (out / "report2.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
