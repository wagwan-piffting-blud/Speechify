"""Codec-IMMUNE probe: match F0 micro-contours, read from the bitstream.

## Why the previous probes were invalid

Waveform NCC across an ACELP boundary cannot work: the coder transmits ~1.2
bits/sample and RECONSTRUCTS the rest, so bit-level identity -- the only thing
that made NCC recording-specific -- is destroyed whether or not the recordings
are shared. The 0.9999 "ceiling" used earlier was measured on byte-identical
material through the mp3 channel only, so it was the WRONG yardstick and the
conclusion drawn from it ("S4 does not match ScanSoft") is RETRACTED.

Codec-independent spectral features fail for the opposite reason: log-mel/CMVN
cosine separated a TRUE match (0.9643) from same-voice-different-recordings
(0.9577) by 0.0066. It measures voice, not take.

## What survives, and why it is exact

What ACELP transmits, it transmits exactly. The pitch lag is not a degraded
copy of anything -- it IS the encoder's measurement of the original recording,
stored per 80-sample subframe (3.63 ms at 22050) at integer-sample precision.
We read it straight out of the bitstream; no decoding, no codec loss.

Two properties make the comparison fair on both sides:

  * Speechify applies NO pitch modification, so S4's realized F0 is the unit's
    own F0 -- the original recording's pitch, unmodified.
  * PSOLA does not contaminate the ScanSoft side, because the lag is chosen at
    ENCODE time, long before PSOLA runs at synthesis.

F0 micro-contour (jitter, exact period lengths) is stochastic and take-specific,
which is the recording identity that spectral envelope lacks.

## Calibration, run before any S4 number is read

    CEILING      ours render F0  vs our own tom8.vdb F0
                 A known-true match: our render IS made of those units.
    SPECIFICITY  ours render F0  vs NextUp Tom lag track
                 Same voice, different recordings.
    FLOOR        reversed S4 F0, and a different-speaker corpus

    CEILING << SPECIFICITY (in cents error) -> take-specific, S4 arms readable
    CEILING ~= SPECIFICITY                  -> not take-specific; report the
                                               question as unanswerable

⚠ Score is MEAN ABSOLUTE ERROR IN CENTS over a 120 ms contour -- LOWER IS
BETTER, the opposite direction to every NCC table in this project.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import avg_recover_test as A                                   # noqa: E402
import office_gap as og                                        # noqa: E402
import vdb_index as vx                                         # noqa: E402
from uid_closed import dump_records                            # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
REF_DIR = Path(r"/home/wags/ctmp/extra_refs")

CODSB = {
    "NextUp Tom": r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
    "RS4 Tom": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
    "CTL Samantha": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_samantha_full_155mrf22_270_06.dat",
}
HDR, FB, NB = 41176, 49, 392
SR22, SR8 = 22050.0, 8000.0
GRID = 0.005                      # common 5 ms grid
SEG = 24                          # 120 ms contour
W17 = [8, 8, 8, 8, 8,
       9, 8, 5, 20, 6, 4, 17, 4, 17,
       5, 8, 5, 20, 6, 4, 17, 4, 17,
       9, 8, 5, 20, 6, 4, 17, 4, 17,
       5, 8, 5, 20, 6, 4, 17, 4, 17]
PER = (len(W17) - 5) // 4


def lag_track(path, limit=0):
    """Per-subframe pitch lag straight from the bitstream -> (f0 Hz, pgain)."""
    body = np.fromfile(path, dtype=np.uint8)[HDR:]
    n = len(body) // FB
    if limit:
        n = min(n, limit)
    bits = np.unpackbits(body[:n * FB].reshape(n, FB), axis=1,
                         bitorder="little")[:, :NB]
    fld = np.zeros((n, len(W17)), np.int64)
    p = 0
    for i, w in enumerate(W17):
        fld[:, i] = (bits[:, p:p + w].astype(np.int64)
                     * (1 << np.arange(w))).sum(axis=1)
        p += w
    lags = np.zeros((n, 4), np.int64)
    pg = np.zeros((n, 4), np.int64)
    prev = np.full(n, 54, np.int64)
    for s in range(4):
        idx = fld[:, 5 + s * PER]
        pg[:, s] = fld[:, 6 + s * PER]
        lag = (idx + 54) if s % 2 == 0 else (prev - 15 + idx)
        lags[:, s] = lag
        prev = lag
    f0 = SR22 / np.maximum(lags.reshape(-1).astype(np.float64), 1.0)
    return f0, pg.reshape(-1)


def f0_from_audio(x, sr, hop_s=GRID, fmin=60.0, fmax=400.0, win_s=0.040):
    """Autocorrelation F0 with parabolic interpolation, batched on GPU."""
    W = int(win_s * sr)
    H = max(1, int(hop_s * sr))
    n = (len(x) - W) // H + 1
    if n < 4:
        return np.zeros(0), np.zeros(0)
    out_f, out_r = [], []
    nf = 1 << int(np.ceil(np.log2(2 * W)))
    lo, hi = int(sr / fmax), min(int(sr / fmin), W - 2)
    CH = 200000
    for c0 in range(0, n, CH):
        c1 = min(n, c0 + CH)
        idx = (np.arange(c0, c1) * H)[:, None] + np.arange(W)[None, :]
        fr = torch.from_numpy(
            np.ascontiguousarray(x[idx], dtype=np.float32)).cuda()
        fr = fr - fr.mean(dim=1, keepdim=True)
        S = torch.fft.rfft(fr, nf)
        ac = torch.fft.irfft(S * S.conj(), nf)[:, :hi + 2]
        e = ac[:, :1].clamp(min=1e-6)
        seg = ac[:, lo:hi]
        k = seg.argmax(dim=1) + lo
        r = ac.gather(1, k[:, None]).squeeze(1) / e.squeeze(1)
        km1 = ac.gather(1, (k - 1)[:, None]).squeeze(1)
        kp1 = ac.gather(1, (k + 1)[:, None]).squeeze(1)
        den = (km1 - 2 * ac.gather(1, k[:, None]).squeeze(1) + kp1)
        delta = torch.where(den.abs() > 1e-9, 0.5 * (km1 - kp1) / den,
                            torch.zeros_like(den))
        kf = k.float() + delta.clamp(-1, 1)
        out_f.append((sr / kf.clamp(min=1.0)).cpu().numpy())
        out_r.append(r.cpu().numpy())
        del fr, S, ac
    return np.concatenate(out_f), np.concatenate(out_r)


def to_grid(f0, src_hop):
    """Resample an F0 track onto the common GRID by linear interpolation."""
    t = np.arange(len(f0)) * src_hop
    g = np.arange(0, t[-1], GRID)
    return np.interp(g, t, f0)


def segments(f0, mask, cap, rng):
    ok = np.convolve(mask.astype(np.float32), np.ones(SEG), "valid") == SEG
    pos = np.flatnonzero(ok)
    if len(pos) == 0:
        return np.zeros((0, SEG), np.float32)
    rng.shuffle(pos)
    pos = pos[:cap]
    return np.stack([f0[p:p + SEG] for p in pos]).astype(np.float32)


def cents(a):
    return 1200.0 * np.log2(np.maximum(a, 1.0) / 100.0)


def best_error(probes, hay, chunk=2_000_000):
    """Min over all positions of RMS cents error. Squared distance is
    decomposable, so this is a matmul rather than a broadcast."""
    P = torch.from_numpy(probes).cuda()
    pn = (P * P).sum(1, keepdim=True)
    best = torch.full((len(P),), 1e9, device="cuda")
    H = torch.from_numpy(hay).cuda()
    n = len(H) - SEG + 1
    for s0 in range(0, n, chunk):
        s1 = min(n, s0 + chunk)
        idx = torch.arange(s0, s1, device="cuda")[:, None] + \
            torch.arange(SEG, device="cuda")[None, :]
        Wv = H[idx]
        d = pn + (Wv * Wv).sum(1)[None, :] - 2.0 * (P @ Wv.T)
        best = torch.minimum(best, d.min(dim=1).values)
        del Wv, d, idx
    return torch.sqrt(best.clamp(min=0) / SEG).cpu().numpy()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probes", type=int, default=400)
    ap.add_argument("--limit-frames", type=int, default=0)
    a = ap.parse_args()
    rng = np.random.default_rng(11)
    tmp = Path(tempfile.mkdtemp(prefix="f0fp_"))

    print("building probe F0 tracks")
    stems = sorted({p.name[:-len(".crs.txt")] for p in REF_DIR.glob("*.crs.txt")
                    if (REF_DIR / f"{p.name[:-len('.crs.txt')]}.wav").exists()})
    arms = {"ours render": [], "real S4": [], "reversed S4": []}
    for s in stems:
        text = " ".join((REF_DIR / f"{s}.crs.txt").read_text(encoding="utf-8")
                        .replace("\r", " ").replace("\n", " ").split())
        cw = tmp / f"{s}_c.wav"
        dump_records(text, cw, tmp / f"{s}.ndjson")
        if cw.exists():
            arms["ours render"].append(A.load_wav(cw))
        rp = og.to_8k(REF_DIR / f"{s}.wav", tmp / f"{s}_r.wav")
        if rp:
            r = A.load_wav(rp)
            arms["real S4"].append(r)
            arms["reversed S4"].append(r[::-1].copy())

    probes, index = [], []
    for nm, xs in arms.items():
        segs = []
        for x in xs:
            f0, rr = f0_from_audio(np.asarray(x, np.float64), SR8)
            segs.append(segments(cents(f0), rr > 0.45,
                                 a.probes // max(1, len(xs)) + 4, rng))
        S = np.concatenate([s for s in segs if len(s)])
        S = S[:a.probes]
        index.append((nm, sum(len(p) for p in probes), len(S)))
        probes.append(S)
        print(f"  {nm:<14s} {len(S)} contours")
    Q = np.concatenate(probes)

    print("\nbuilding haystack F0 tracks")
    hays = {}
    vdb = np.load(vx.CACHE / "tom8.i16.npy", mmap_mode="r")
    f0, rr = f0_from_audio(np.asarray(vdb, np.float64), SR8)
    hays["ours tom8.vdb"] = cents(np.where(rr > 0.45, f0, 100.0))
    print(f"  ours tom8.vdb   {len(f0):,} points from audio")
    for nm, path in CODSB.items():
        f0b, pg = lag_track(path, a.limit_frames)
        sub_hop = 80.0 / SR22
        g = to_grid(f0b, sub_hop)
        gp = to_grid(pg.astype(np.float64), sub_hop)
        hays[nm] = cents(np.where(gp > 90, g, 100.0))
        print(f"  {nm:<14s} {len(g):,} points from the BITSTREAM")

    res = {}
    for nm, H in hays.items():
        print(f"\nsearching {nm} ({len(H):,} positions)", flush=True)
        e = best_error(Q, H.astype(np.float32))
        row = {}
        for an, off, n in index:
            x = e[off:off + n]
            row[an] = {"median": float(np.median(x)),
                       "p10": float(np.percentile(x, 10))}
        res[nm] = row
        torch.cuda.empty_cache()

    print("\n" + "=" * 78)
    print("F0 CONTOUR MATCH — mean cents error over 120 ms (LOWER IS BETTER)")
    print(f"  {'haystack':<16s}{'arm':<15s}{'median':>10s}{'p10':>10s}")
    print("-" * 78)
    for nm in hays:
        for an, _o, _n in index:
            d = res[nm][an]
            print(f"  {nm if an == index[0][0] else '':<16s}{an:<15s}"
                  f"{d['median']:>10.2f}{d['p10']:>10.2f}")
        print()

    print("=" * 78)
    print("CALIBRATION")
    ceil = res["ours tom8.vdb"]["ours render"]["median"]
    spec = res["NextUp Tom"]["ours render"]["median"]
    fl = res["ours tom8.vdb"]["reversed S4"]["median"]
    print(f"  CEILING     ours render vs our own VDB   : {ceil:.2f} cents")
    print(f"  SPECIFICITY ours render vs NextUp Tom    : {spec:.2f} cents")
    print(f"  FLOOR       reversed S4 vs our own VDB   : {fl:.2f} cents")
    if spec - ceil < 0.25 * max(fl - ceil, 1e-6):
        print("\n  >>> NOT TAKE-SPECIFIC. A known-true match scores like"
              " same-voice-\n      different-recordings, so no S4 number here"
              " decides provenance.")
    else:
        print("\n  >>> TAKE-SPECIFIC. Read each S4 arm against that haystack's"
              "\n      own 'ours render' and the floor.")
    p = DATA / "f0_fingerprint.json"
    p.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
