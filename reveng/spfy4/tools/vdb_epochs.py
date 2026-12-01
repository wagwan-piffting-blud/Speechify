#!/usr/bin/env python3
"""
Phase 3 - glottal-closure (pitch-mark) asset for the Tom VDB.

WHY: Speechify realizes prosody by SELECTION only, and the 2026-08-04 probes
showed that cannot reach Speechify-4's regularised contours. Adding PSOLA is
the fix, but the first attempt sounded robotic because it ran on the FINAL
concatenated 8 kHz WAV using autocorrelation-guessed epochs. Nuance VE does
the same job cleanly because it ships a PRECOMPUTED pitch-mark track and
applies PSOLA per unit BEFORE the join ("PMK data not available, PSOLA not
possible"). This builds the equivalent asset for tom8.vdb.

WHAT IS MARKED: the VDB's RECORDINGS, not the 169,579 units. Units are spans
(file_idx, lp_ms, dur_ms) into recordings and overlap heavily, so marking
recordings avoids duplicated work and - more importantly - gives the detector
continuous pitch context instead of isolated fragments. A unit's epochs are
then just the marks falling in [lp_ms*8, (lp_ms+dur_ms)*8].

METHOD (offline, so we can afford to be careful):
  1. pyworld harvest -> F0 contour = expected period + voicing per frame.
  2. LPC (order 10) inverse filter -> residual; glottal closures show up as
     large negative-going spikes.
  3. Dynamic programming over candidate peaks: maximise residual salience
     while penalising deviation from the locally expected period. This is
     what makes it robust where naive peak-picking wanders.
  4. Unvoiced/silence: uniform pseudo-marks so OLA still reconstructs.

QC: the decisive test is IDENTITY RESYNTHESIS - running PSOLA at pitch factor
1.0 through these marks must reproduce the input. If it does not, the marks
are wrong. Reported as segmental SNR.

    /home/wags/.venvs/speechify/bin/python vdb_epochs.py --qc --limit 40
    /home/wags/.venvs/speechify/bin/python vdb_epochs.py --workers 20
"""
import argparse
import struct
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pyworld as pw
from scipy.linalg import solve_toeplitz
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config

SR = 8000
XOR = 0xCE
OUT_NPZ = config.DATA_DIR / "tom8_epochs.npz"

F0_FLOOR, F0_CEIL = 60.0, 200.0
FRAME_MS = 10.0
LPC_ORDER = 10
DEV_PENALTY = 6.0        # weight on |log period deviation| in the DP
UNVOICED_PERIOD = 80     # 10 ms pseudo-period for unvoiced/silence


# ---------------------------------------------------------------- VDB access
def load_xor(path):
    """De-obfuscate the whole VDB.

    NOTE: the repo's original helper in reveng/voice_cloning/extract_vdb_wavs.py
    is `bytes(b ^ XOR for b in ...)` - a pure-Python loop over 59.5 M bytes.
    That is minutes of CPU and ~1.5 GB of transient allocation PER CALL. Never
    call it inside a worker; vectorise, and decode ONCE in the parent.
    """
    raw = np.frombuffer(Path(path).read_bytes(), dtype=np.uint8)
    return (raw ^ XOR).tobytes()


def riff_chunks(data, start=12, end=None):
    end = len(data) if end is None else end
    pos = start
    while pos + 8 <= end:
        tag = data[pos:pos + 4]
        sz = struct.unpack_from("<I", data, pos + 4)[0]
        yield tag, pos + 8, sz
        pos += 8 + sz + (sz & 1)


def parse_vdb_indx(vdb):
    """Recording name -> (absolute offset, size) plus the data chunk start.

    Entry format is [u32 offset][u16 namelen][name], with count+1 entries;
    a record's SIZE is not stored, it is the delta to the next entry's
    offset. (Kept identical to reveng/voice_cloning/extract_vdb_wavs.py -
    the working reference implementation.)
    """
    data_ds = indx_ds = None
    for tag, ds, _sz in riff_chunks(vdb):
        if tag == b"data":
            data_ds = ds
        elif tag == b"indx":
            indx_ds = ds
    if data_ds is None or indx_ds is None:
        raise RuntimeError("VDB missing data/indx chunk")

    count = struct.unpack_from("<I", vdb, indx_ds)[0]
    pos = indx_ds + 4
    entries = []
    for _ in range(count + 1):
        off = struct.unpack_from("<I", vdb, pos)[0]
        nlen = struct.unpack_from("<H", vdb, pos + 4)[0]
        name = vdb[pos + 6:pos + 6 + nlen].decode("latin-1",
                                                  errors="replace").rstrip("\x00")
        entries.append((off, name))
        pos += 6 + nlen

    recs = {}
    for i in range(len(entries) - 1):
        off, name = entries[i]
        sz = entries[i + 1][0] - off
        if sz > 0 and name:
            recs[name] = (data_ds + off, sz)
    return recs, data_ds


_ULAW = None


def ulaw_decode(buf):
    global _ULAW
    if _ULAW is None:
        t = np.empty(256, dtype=np.int16)
        for i in range(256):
            u = ~i & 0xFF
            sign = u & 0x80
            exp = (u >> 4) & 0x07
            man = u & 0x0F
            mag = ((man << 3) + 0x84) << exp
            mag -= 0x84
            t[i] = -mag if sign else mag
        _ULAW = t
    return _ULAW[np.frombuffer(buf, dtype=np.uint8)].astype(np.float64)


# ------------------------------------------------------------- epoch marking
def lpc_residual(x):
    """Frame-wise LPC inverse filtering -> excitation residual."""
    fl, hop = 200, 80
    res = np.zeros_like(x)
    wsum = np.zeros_like(x)
    win = np.hanning(fl)
    for i in range(0, max(1, len(x) - fl), hop):
        seg = x[i:i + fl]
        if len(seg) < fl or np.all(seg == 0):
            continue
        sw = seg * win
        ac = np.correlate(sw, sw, "full")[fl - 1:fl + LPC_ORDER]
        if ac[0] <= 1e-9:
            continue
        try:
            a = solve_toeplitz((ac[:LPC_ORDER], ac[:LPC_ORDER]),
                               ac[1:LPC_ORDER + 1])
        except Exception:
            continue
        e = seg.copy()
        for k in range(1, LPC_ORDER + 1):
            e[k:] -= a[k - 1] * seg[:-k]
        res[i:i + fl] += e * win
        wsum[i:i + fl] += win
    return res / np.maximum(wsum, 1e-9)


def mark_recording(x):
    """Return (marks, voiced_flag_per_mark) for one decoded recording."""
    if len(x) < 256:
        return np.zeros(0, np.int32), np.zeros(0, np.uint8)
    f0, t = pw.harvest(x, SR, f0_floor=F0_FLOOR, f0_ceil=F0_CEIL,
                       frame_period=FRAME_MS)
    f0 = pw.stonemask(x, f0, t, SR)
    hop = int(SR * FRAME_MS / 1000)

    def period_at(n):
        fi = min(len(f0) - 1, max(0, n // hop))
        return (SR / f0[fi], True) if f0[fi] > 0 else (UNVOICED_PERIOD, False)

    res = -lpc_residual(x)          # closures are negative-going in x
    # Candidate peaks: local maxima of the negated residual.
    cand = np.flatnonzero((res[1:-1] > res[:-2]) & (res[1:-1] >= res[2:])) + 1
    if len(cand) == 0:
        return np.zeros(0, np.int32), np.zeros(0, np.uint8)
    sal = res[cand]
    sal = (sal - sal.min()) / (np.ptp(sal) + 1e-9)   # ndarray.ptp() is gone in numpy 2

    marks, voiced = [], []
    pos = int(cand[0])
    n = len(x)
    guard = 0
    while pos < n and guard < 4 * n // 20:
        guard += 1
        per, is_v = period_at(pos)
        if not is_v:
            marks.append(pos)
            voiced.append(0)
            pos += int(per)
            continue
        # DP-lite: among candidates in [0.6, 1.6] x expected period ahead,
        # take the one maximising salience minus period deviation.
        lo, hi = pos + int(0.6 * per), pos + int(1.6 * per)
        i0, i1 = np.searchsorted(cand, lo), np.searchsorted(cand, hi)
        marks.append(pos)
        voiced.append(1)
        if i1 <= i0:
            pos += int(per)
            continue
        seg_c, seg_s = cand[i0:i1], sal[i0:i1]
        dev = np.abs(np.log((seg_c - pos) / per))
        pos = int(seg_c[int(np.argmax(seg_s - DEV_PENALTY * dev))])
    return np.asarray(marks, np.int32), np.asarray(voiced, np.uint8)


# -------------------------------------------------------------------- QC
def mark_quality(x, marks, voiced):
    """Epoch-quality metrics.

    NOTE: resynthesising at pitch factor 1.0 is NOT a valid check - PSOLA at
    unity is identity by construction (you multiply by a window and divide by
    the same window), so it reports ~240 dB regardless of where the marks sit.
    What actually matters for PSOLA is whether marks are PITCH-SYNCHRONOUS:

      cycle_corr  correlation between adjacent pitch-period waveforms aligned
                  at consecutive marks. If marks sit at the same phase of each
                  glottal cycle this is high (>0.9); if they drift, it falls.
                  This is the real quality measure.
      period_err  median |mark spacing - pyworld expected period| / period,
                  over voiced marks. Tracks whether marks follow F0.
    """
    if len(marks) < 4:
        return np.nan, np.nan
    corrs, errs = [], []
    f0, t = pw.harvest(x, SR, f0_floor=F0_FLOOR, f0_ceil=F0_CEIL,
                       frame_period=FRAME_MS)
    f0 = pw.stonemask(x, f0, t, SR)
    hop = int(SR * FRAME_MS / 1000)
    for i in range(len(marks) - 2):
        if not voiced[i]:
            continue
        p = int(marks[i + 1] - marks[i])
        q = int(marks[i + 2] - marks[i + 1])
        if p < 8 or q < 8:
            continue
        a, b = int(marks[i]), int(marks[i + 1])
        if a < 0 or b + p >= len(x):
            continue
        s1 = x[a:a + p]
        s2 = x[b:b + p]                     # same length, next cycle
        d1 = np.linalg.norm(s1) * np.linalg.norm(s2)
        if d1 > 1e-9:
            corrs.append(float(np.dot(s1, s2) / d1))
        fi = min(len(f0) - 1, max(0, a // hop))
        if f0[fi] > 0:
            exp = SR / f0[fi]
            errs.append(abs(p - exp) / exp)
    return (float(np.median(corrs)) if corrs else np.nan,
            float(np.median(errs)) if errs else np.nan)


def uniform_marks(x):
    """CONTROL: marks at the locally expected period but with NO epoch
    detection - i.e. period-correct, phase-arbitrary. If the real detector
    cannot beat this on cycle_corr, its peak-picking is adding nothing."""
    f0, t = pw.harvest(x, SR, f0_floor=F0_FLOOR, f0_ceil=F0_CEIL,
                       frame_period=FRAME_MS)
    f0 = pw.stonemask(x, f0, t, SR)
    hop = int(SR * FRAME_MS / 1000)
    marks, voiced, pos = [], [], 0
    while pos < len(x):
        fi = min(len(f0) - 1, max(0, pos // hop))
        if f0[fi] > 0:
            per, v = SR / f0[fi], 1
        else:
            per, v = UNVOICED_PERIOD, 0
        marks.append(pos)
        voiced.append(v)
        pos += int(per)
    return np.asarray(marks, np.int32), np.asarray(voiced, np.uint8)


def _job(args):
    """Worker: receives only this recording's already-decoded bytes."""
    name, chunk, control = args
    # bytes -> mu-law VDB fragment; ndarray -> already-decoded PCM (--wavdir)
    x = chunk if isinstance(chunk, np.ndarray) else ulaw_decode(chunk)
    marks, voiced = (uniform_marks(x) if control else mark_recording(x))
    corr, perr = mark_quality(x, marks, voiced)
    return name, marks, voiced, corr, perr, len(x)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vdb", default=str(config.TOM_VDB))
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--qc", action="store_true",
                    help="report quality metrics only, do not write")
    ap.add_argument("--control", action="store_true",
                    help="use uniform (phase-arbitrary) marks as a baseline")
    ap.add_argument("--wavdir",
                    help="POSITIVE CONTROL: run on continuous-speech WAVs "
                         "instead of VDB fragments. The VDB's records are "
                         "heavily trimmed fragments, so adjacent pitch "
                         "periods often straddle a splice - cycle_corr may be "
                         "capped by the MATERIAL. Running the same detector on "
                         "continuous speech separates 'detector is broken' "
                         "from 'fragments are hard'.")
    args = ap.parse_args()

    if args.wavdir:
        import soundfile as sf
        from math import gcd
        from scipy.signal import resample_poly
        wavs = sorted(Path(args.wavdir).glob("*.wav"))
        if args.limit:
            wavs = wavs[:args.limit]
        print(f"{len(wavs)} continuous-speech WAVs (positive control)")
        jobs = []
        for w in wavs:
            y, sr = sf.read(str(w), dtype="float64")
            if y.ndim > 1:
                y = y.mean(axis=1)
            if sr != SR:
                g = gcd(int(sr), SR)
                y = resample_poly(y, SR // g, sr // g)
            # hand workers PCM directly (mu-law path bypassed)
            jobs.append((w.stem, np.ascontiguousarray(y * 32768.0),
                         args.control))
    else:
        print(f"loading {args.vdb}")
        vdb = load_xor(args.vdb)          # decoded ONCE, in the parent
        recs, _ = parse_vdb_indx(vdb)
        names = sorted(recs)
        if args.limit:
            names = names[:args.limit]
        print(f"{len(names)} recordings")
        # Ship each worker only its own (small) slice, never the whole VDB.
        jobs = [(n, vdb[recs[n][0]:recs[n][0] + recs[n][1]], args.control)
                for n in names]
        del vdb
    out, corrs, perrs, tot_marks, tot_samp = {}, [], [], 0, 0
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(_job, j) for j in jobs]
        for f in tqdm(as_completed(futs), total=len(futs), desc="epochs"):
            name, marks, voiced, corr, perr, nsamp = f.result()
            out[name] = marks
            out[name + "|v"] = voiced
            tot_marks += len(marks)
            tot_samp += nsamp
            if not np.isnan(corr):
                corrs.append(corr)
            if not np.isnan(perr):
                perrs.append(perr)

    c, e = np.array(corrs), np.array(perrs)
    print(f"\nmarks: {tot_marks:,} over {tot_samp / SR:.0f} s "
          f"({len(jobs)} items)")
    if len(c):
        print(f"cycle_corr  median {np.median(c):.3f}  "
              f"p10 {np.percentile(c, 10):.3f}  p90 {np.percentile(c, 90):.3f}"
              f"   below 0.80: {(c < 0.80).sum()}/{len(c)}")
    if len(e):
        print(f"period_err  median {np.median(e):.3f}  "
              f"p90 {np.percentile(e, 90):.3f}"
              f"   above 0.15: {(e > 0.15).sum()}/{len(e)}")
    if not args.qc:
        np.savez_compressed(OUT_NPZ, **out)
        print(f"wrote {OUT_NPZ}")


if __name__ == "__main__":
    main()
