"""Is the audio retail Speechify Tom lacks (the restore plan's gaps) inside ScanSoft Tom (NextUp, 2004) or RealSpeak
Solo v4 Tom (2006)? Both inventories are decoded already (22.05 kHz, ACELP-coded once):
/mnt/oldc/tmp/nomorekillmyvibe/codsb_corpus/{nextup_tom_full,rs4_tom_full}.wav.

Method: normalised cross-correlation at 8 kHz, 150-1600 Hz, of 400 ms of RETAIL audio against the whole inventory.
  control +  60 random voiced retail stretches: found or not? (are these the same recordings at all)
  control -  the same 60 played backwards: same spectrum, cannot match -> the level chance reaches
  gaps       for each gap of p0.json: the 400 ms before it and the 400 ms after it. Both found, and the distance
             between the two finds = the gap's length -> the missing audio is there, between them; it is cut out to
             OUT/<inventory>/<rec>_<unit>.wav (22.05 kHz, 0.4 s either side) and compared with the audio recovered
             from the NOAA clips. Distance 0 -> that inventory has the same cut.
  piece      the "radar in-" piece (no retail neighbours): its NOAA clip audio searched directly.
  MTCUF_DATA=/home/wags/Documents/mtcuf/data python gap_in_scansoft.py OUT_DIR"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from scipy.signal import butter, resample_poly, sosfiltfilt

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import paths, voicedb  # noqa: E402

# local copies of /mnt/oldc/tmp/nomorekillmyvibe/codsb_corpus/ (the old Windows image need not be mounted)
INV = {"scansoft": "/home/wags/ctmp/s2lab/oldc_copy/codsb_corpus/nextup_tom_full.wav",
       "realspeak": "/home/wags/ctmp/s2lab/oldc_copy/codsb_corpus/rs4_tom_full.wav"}
P0 = Path("/home/wags/ctmp/s2lab/restore/p0")
PIECE = Path("/home/wags/ctmp/s2lab/restore/pieces/new_radar_in.json")
CLIPS = Path("/mnt/d/__crs/wayback_by_speaker/tom")
L = 3200
C = 1 << 22
SOS = butter(4, [150, 1600], btype="band", fs=8000, output="sos")
DEV = "cuda"


def band(x):
    return sosfiltfilt(SOS, x.astype(np.float64)).astype(np.float32)


def inventory(name, out):
    f = out / f"{name}_8k.npy"
    if f.exists():
        return np.load(f, mmap_mode="r")
    x, sr = sf.read(INV[name], dtype="float32")
    assert sr == 22050
    y = band(resample_poly(x, 160, 441))
    np.save(f, y)
    return y


def search(inv, temps):
    """Best and second-best (another place) NCC of each 400 ms template over the inventory -> (ncc, pos, second)."""
    T = torch.tensor(np.stack(temps), device=DEV)
    T = T - T.mean(1, keepdim=True)
    et = (T ** 2).sum(1)
    n = len(temps)
    best = [[] for _ in range(n)]
    for a in range(0, len(inv) - L, C - L):
        x = torch.tensor(np.asarray(inv[a:a + C]), device=DEV)
        m = len(x)
        if m < C:
            x = torch.nn.functional.pad(x, (0, C - m))
        X = torch.fft.rfft(x)
        cs = torch.cumsum(torch.nn.functional.pad(x.double() ** 2, (1, 0)), 0)
        e = (cs[L:] - cs[:-L]).float()[:C - L]
        ok = e > 1e-3 * e.median()
        for b in range(0, n, 16):
            F = torch.fft.rfft(torch.nn.functional.pad(T[b:b + 16], (0, C - L)))
            cc = torch.fft.irfft(X[None] * F.conj(), n=C)[:, :C - L]
            ncc = cc / torch.sqrt(e[None] * et[b:b + 16, None] + 1e-12)
            ncc = torch.where(ok[None], ncc, torch.zeros_like(ncc))
            ncc[:, max(m - L, 0):] = 0
            peak = ncc == torch.nn.functional.max_pool1d(ncc[:, None], 801, 1, 400)[:, 0]
            v, i = torch.topk(torch.where(peak, ncc, torch.zeros_like(ncc)), 6, dim=1)
            for k in range(len(v)):
                best[b + k] += [(float(v[k, j]), a + int(i[k, j])) for j in range(6)]
    out = []
    for cand in best:
        cand.sort(reverse=True)
        keep = []
        for v, p in cand:
            if all(abs(p - q) > 400 for _, q in keep):
                keep.append((v, p))
            if len(keep) == 8:
                break
        out.append(keep)
    return out


def together(left, right, want, slack):
    """The best pair (left find, right find) whose distance is want +- slack samples -> (ncc l, ncc r, pos l, pos r)."""
    best = None
    for vl, pl in left:
        for vr, pr in right:
            if abs(pr - (pl + L) - want) <= slack and min(vl, vr) >= 0.5 and (best is None or vl + vr > best[0] + best[1]):
                best = (vl, vr, pl, pr)
    return best


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    st, du, _, _ = voicedb.units()
    st, du = st.astype(np.int64), du.astype(np.int64)
    tom = np.memmap(paths.TOM8, np.float32, "r")
    rng = np.random.default_rng(1)
    gaps = json.loads((P0 / "p0.json").read_text())

    def ctx(a):
        seg = np.asarray(tom[max(a - 800, 0):a + L + 800], np.float32)
        return band(seg)[a - max(a - 800, 0):][:L]

    # controls: 120 random retail stretches of 800 ms, each as two neighbouring 400 ms halves; then the same halves
    # played backwards (cannot match)
    NC = 120
    pos = []
    while len(pos) < NC:
        a = int(rng.integers(8000, len(tom) - 3 * L))
        if np.sqrt(np.mean(np.asarray(tom[a:a + 2 * L]) ** 2)) > 0.04:
            pos.append(a)
    temps = [ctx(a + h * L) for a in pos for h in (0, 1)]
    temps += [t[::-1].copy() for t in temps]
    spans = []
    for g in gaps:
        u = g["unit"]
        e, s = int(st[u] + du[u]), int(st[u + 1])
        spans.append((e, s))
        temps += [ctx(e - L), ctx(s)]
    piece = json.loads(PIECE.read_text())
    clip, sr = sf.read(str(CLIPS / f"{piece['ref_stem']}.wav"), dtype="float32")
    assert sr == 8000
    pa = int(piece["a"])
    plen = int(piece["ms"] * 8)
    pb = band(clip[max(pa - 800, 0):pa + plen + 800])[pa - max(pa - 800, 0):][:plen]
    pt = [pb[k:k + L] for k in (0, max(plen - L, 0))] if plen >= L else []
    temps += pt
    report = {}
    for name in INV:
        inv = inventory(name, out)
        r = search(inv, temps)
        G0 = 4 * NC
        # a stretch is in the inventory when its two halves are found next to each other (within 2 ms)
        plus = [together(r[2 * k], r[2 * k + 1], 0, 16) for k in range(NC)]
        minus = [together(r[2 * NC + 2 * k + 1], r[2 * NC + 2 * k], 0, 16) for k in range(NC)]
        got = [p for p in plus if p]
        print(f"\n== {name}: {len(inv) / 8000 / 3600:.2f} h")
        print(f"   control -: {sum(m is not None for m in minus)} of {NC} backwards stretches 'found' (two halves side by side)")
        print(f"   control +: {len(got)} of {NC} random retail stretches found, two halves side by side; "
              f"NCC of the found halves median {np.median([min(p[0], p[1]) for p in got]) if got else 0:.3f}; "
              f"best single NCC, all stretches, median {np.median([r[2 * k][0][0] for k in range(NC)]):.3f}, backwards {np.median([r[2 * NC + 2 * k][0][0] for k in range(NC)]):.3f}")
        (out / name).mkdir(exist_ok=True)
        x22 = None
        rows = []
        tally = {"audio is there": 0, "sides found together, other distance": 0, "sides not found together": 0}
        for k, g in enumerate(gaps):
            left, right = r[G0 + 2 * k], r[G0 + 2 * k + 1]
            want = g["hole"]
            row = {"rec": g["rec"], "unit": g["unit"], "text": g["text"], "status": g["status"][:7], "hole_ms": g["hole"] / 8,
                   "left": round(left[0][0], 3), "right": round(right[0][0], 3)}
            hit = together(left, right, want, 16) or together(left, right, 8000, 8160)
            if hit:
                vl, vr, pl, pr = hit
                row["left"], row["right"] = round(vl, 3), round(vr, 3)
                sep = pr - (pl + L)
                row["between_ms"] = sep / 8
                if abs(sep - want) <= 16:
                    row["verdict"] = "audio is there"
                    if x22 is None:
                        x22, _ = sf.read(INV[name], dtype="float32")
                    a22, b22 = int((pl + L) * 441 / 160), int(pr * 441 / 160)
                    sf.write(out / name / f"{g['rec']}_{g['unit']}.wav", x22[max(a22 - 8820, 0):b22 + 8820], 22050, subtype="PCM_16")
                    sf.write(out / name / f"{g['rec']}_{g['unit']}_gap_only.wav", x22[a22:b22], 22050, subtype="PCM_16")
                    f = P0 / f"{g['rec']}_{g['unit']}.npy"
                    if f.exists():
                        ours = band(np.load(f).astype(np.float32) / 32768.0)
                        theirs = np.asarray(inv[pl + L - 40:pr + 40], np.float32)
                        if len(ours) >= 160 and len(theirs) >= len(ours):
                            cc = np.correlate(theirs, ours, "valid")
                            en = np.sqrt(np.convolve(theirs ** 2, np.ones(len(ours)), "valid") * (ours ** 2).sum() + 1e-12)
                            row["ncc_with_clip_audio"] = round(float((cc / en).max()), 3)
                else:
                    row["verdict"] = "sides found together, other distance"
            else:
                row["verdict"] = "sides not found together"
            tally[row["verdict"]] += 1
            rows.append(row)
        print("   gaps: " + "; ".join(f"{k} {v}" for k, v in tally.items()))
        for row in rows:
            print(f"      {row['rec']:16s} after unit {row['unit']:6d} '{row['text']}' {row['hole_ms']:6.1f} ms [{row['status']}]  left {row['left']:.2f} right {row['right']:.2f}  "
                  f"{row['verdict']}" + (f", between {row['between_ms']:.1f} ms" if "between_ms" in row else "")
                  + (f", NCC with the clip audio {row['ncc_with_clip_audio']:.2f}" if "ncc_with_clip_audio" in row else ""))
        pr_ = r[G0 + 2 * len(gaps):]
        ph = None
        if len(pr_) == 2:
            ph = together(pr_[0], pr_[1], max(plen - L, 0) - L, 16)
            print(f"   'radar in-' piece ({piece['ms']} ms, searched with its NOAA clip audio): "
                  + (f"FOUND, start NCC {ph[0]:.3f}, end NCC {ph[1]:.3f}, at {ph[2] / 8000:.2f} s" if ph else
                     f"not found (best single NCC start {pr_[0][0][0]:.3f}, end {pr_[1][0][0]:.3f}; the two ends never land the right distance apart)"))
            if ph:
                if x22 is None:
                    x22, _ = sf.read(INV[name], dtype="float32")
                a22 = int(ph[2] * 441 / 160)
                sf.write(out / name / "new_radar_in.wav", x22[max(a22 - 8820, 0):a22 + int(plen * 441 / 160) + 8820], 22050, subtype="PCM_16")
        report[name] = {"plus_found": len(got), "minus_found": sum(m is not None for m in minus), "controls": NC, "gaps": rows,
                        "piece": ph}
    (out / "report.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
