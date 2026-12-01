#!/usr/bin/env python3
"""
Corpus quality triage — stage 1 of 3 (scan).

Grades every recording in the /mnt/d/__crs bank on DSP quality metrics (windowed)
plus F0/formant trackability (sampled [Tom] era cues), writing per-file rows to
file_quality and per-cue rows to cue_quality in corpus.db. Stage 2
(triage_crepe.py, ASR venv) adds CREPE columns; stage 3 (triage_score.py)
derives fit_f0 / fit_formant / fit_timing / fit_listen scores and tiers.

Quality only — no engine/voice identification (era filter is trusted).

    /home/wags/.venvs/speechify/bin/python triage_scan.py --workers 20
    ... triage_scan.py --limit 20 --no-cues     # DSP-half smoke test
    ... triage_scan.py --calibrate              # the 10 user-verified refs only
    ... triage_scan.py --force                  # re-scan already-scanned files

Never drops existing tables; skips files already in file_quality unless
--force. Cue segment WAVs + pyworld npy tracks persist under
data/triage_segs/<sha1[:12]>/ as the stage-2 work queue.
"""
import argparse
import hashlib
import sqlite3
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pyworld as pw
from scipy.linalg import solve_toeplitz
from scipy.signal import resample_poly, welch
from tqdm import tqdm

import config
import features as F
from slice_refs import ffmpeg_slice

SEGS_DIR = config.DATA_DIR / "triage_segs"

# --- windowed-DSP knobs ------------------------------------------------------
WIN_S          = 30          # seconds per analysis window
WIN_POS        = (0.15, 0.45, 0.75)   # window starts as fraction of file
NF             = 512         # STFT size (32 ms @ 16 k)
HOP            = 256
SPEECH_PCT     = 70          # frame-energy percentile for "speech" frames
QUIET_PCT      = 20          # ... for "quiet" frames (matches clean_recordings)
BW_DROP_DB     = 30          # bandwidth = highest freq within plateau-30 dB
CLIP_RAIL      = 0.985       # ABSOLUTE full-scale rail (mp3 ripple kills
                             # flat-top runs; window-relative peaks miss it)
CLIP_RUN_MIN   = 4           # consecutive near-rail samples = one clip run
FLUX_SPIKE_MAD = 10.0        # flux spike = > median + 10*MAD (skip detector)
TONE_FRAC      = 0.5         # frame is "tone" if one 3-bin line > 50% energy
HUM_SEARCH_HZ  = 2.5         # search half-width around 50/60 Hz
HUM_HARM_HZ    = 3.0         # harmonic peak half-width
VAD_DB         = 34.0        # active = rdb > peak - 34 dB (prior finding)
DROP_FLOOR_DB  = 12.0        # skip gap run = > 12 dB below the pause floor
DROP_DEPTH_DB  = 16.0        # ... and must bottom out > 16 dB below it
DROP_MIN_MS    = 30
DROP_MAX_MS    = 400
RDB_HOP_MS     = 10          # rms-envelope hop for dropout/pump/floor
RDB_FRAME_MS   = 20

# --- cue-trackability knobs --------------------------------------------------
CUE_MIN_MS     = 1500
CUE_MAX_MS     = 6000
OCT_JUMP_ST    = 7.0         # |delta| in st between voiced frames = octave jump
ACT_REL        = 0.10        # active frame = rms > 0.10 * peak rms
LPC_ORDER      = 10
LPC_SR         = 8000
LPC_FRAME_MS   = 25
LPC_HOP_MS     = 10
FORMANT_LO_HZ  = 300.0
FORMANT_HI_HZ  = 3500.0
FORMANT_MAX_BW = 500.0
F0_CEIL_WIDE   = 400.0       # non-Tom fallback cues (Donna is female)
CUE_GAP_DB     = 45.0        # cue-interior deep gap = > 45 dB below cue peak

# The 10 user-verified files (data/v4_verified_refs.md) used by --calibrate.
# (like_pattern, verdict) — resolved against audio_files.basename with LIKE
# (note '_' is a LIKE wildcard; harmless here).
CAL_REFS = [
    ("%KAD94_cycle_2016%",   "perfect"),
    ("%WNG644_TOA%2014%",    "perfect"),
    ("%KHB36_WSWs%2014%",    "perfect"),
    ("%WXL59_TOR%2014%",     "usable"),
    ("%KHB36_cycle_2015%",   "usable"),
    ("%KIH46_SVA%2015%",     "usable"),
    ("%WXJ46_cycle_2016%",   "usable"),
    ("%WXM35_TOA%2016%",     "usable"),
    ("%KZZ43_cycle_2015%",   "discard"),
    ("%WXM71_WSWs%2016%",    "discard"),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS file_quality(
    audio_path        TEXT PRIMARY KEY,
    scanned_utc       TEXT,
    n_windows         INTEGER,
    snr_db            REAL,
    noise_floor_db    REAL,
    bandwidth_hz      REAL,
    hf_speech_pct     REAL,
    hf_silence_pct    REAL,
    clip_rate         REAL,
    clip_runs_per_min REAL,
    clip_pileup       REAL,
    speech_clip_rate  REAL,
    speech_clip_pileup REAL,
    tone_pct          REAL,
    flux_spikes_per_min REAL,
    dc_offset         REAL,
    hum_freq          REAL,
    hum_db            REAL,
    hum_harm_db       REAL,
    hum_drift_cents   REAL,
    rumble_db         REAL,
    dropout_per_min   REAL,
    drop_periodic     INTEGER,
    pump_db           REAL,
    nf_stability_db   REAL,
    n_cues_sampled    INTEGER,
    cue_src           TEXT,
    pw_voiced_frac    REAL,
    pw_oct_jump_rate  REAL,
    crepe_voiced_frac REAL,
    f0_agree_cents    REAL,
    both_voiced_frac  REAL,
    f0_med_hz         REAL,
    f0_med_drift_cents REAL,
    formant_frame_frac REAL,
    f1_jitter_hz      REAL,
    f2_jitter_hz      REAL,
    cue_gap_frac      REAL,
    cue_gap_events    INTEGER,
    fit_f0            REAL,
    fit_formant       REAL,
    fit_timing        REAL,
    fit_listen        REAL,
    tier_f0           TEXT,
    tier_formant      TEXT,
    tier_timing       TEXT,
    tier_listen       TEXT,
    error             TEXT
);
CREATE TABLE IF NOT EXISTS cue_quality(
    cue_id            INTEGER PRIMARY KEY,
    audio_path        TEXT,
    seg_path          TEXT,
    speaker           TEXT,
    dur_ms            INTEGER,
    rms               REAL,
    pw_voiced_frac    REAL,
    pw_oct_jump_rate  REAL,
    pw_f0_med_hz      REAL,
    formant_frame_frac REAL,
    f1_jitter_hz      REAL,
    f2_jitter_hz      REAL,
    crepe_voiced_frac REAL,
    crepe_f0_med_hz   REAL,
    crepe_done        INTEGER DEFAULT 0,
    f0_agree_cents    REAL,
    both_voiced_frac  REAL,
    int_gap_frac      REAL,
    int_gap_events    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_cq_audio ON cue_quality(audio_path);
"""


# ============================= windowed DSP =================================

def decode_window(audio_path, start_s, dur_s, tmpdir):
    """ffmpeg-decode one window to 16 k mono float64, or None."""
    out = str(Path(tmpdir) / f"w{int(start_s * 1000)}.wav")
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{start_s:.2f}",
           "-i", audio_path, "-t", f"{dur_s:.2f}", "-ac", "1",
           "-ar", str(config.ANALYSIS_SR), out]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            return None
        import soundfile as sf
        x, _ = sf.read(out, dtype="float64")
    except Exception:
        return None
    if x.ndim > 1:
        x = x.mean(axis=1)
    return x if len(x) >= NF * 8 else None


def stft_power(x):
    win = np.hanning(NF)
    n = 1 + (len(x) - NF) // HOP
    P = np.empty((n, NF // 2 + 1))
    for i in range(n):
        P[i] = np.abs(np.fft.rfft(x[i * HOP:i * HOP + NF] * win)) ** 2
    return P


def quiet_sample_runs(e, quiet_thresh, n_samples):
    """Contiguous sample spans whose STFT frames are all 'quiet'."""
    quiet = e <= quiet_thresh
    runs, i = [], 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j + 1 < len(quiet) and quiet[j + 1]:
                j += 1
            a = i * HOP
            b = min(n_samples, j * HOP + NF)
            runs.append((a, b))
            i = j + 1
        else:
            i += 1
    return runs


def hum_metrics(x, e, quiet_thresh):
    """(hum_freq, hum_db, hum_harm_db, drift_cents) from quiet-region PSD."""
    runs = quiet_sample_runs(e, quiet_thresh, len(x))
    xq = np.concatenate([x[a:b] for a, b in runs]) if runs else np.array([])
    if len(xq) < 4096:
        return None, None, None, None
    nper = min(8192, len(xq) // 2)
    fr, psd = welch(xq, fs=config.ANALYSIS_SR, nperseg=nper)
    band = (fr >= 30) & (fr <= 400)
    best = (None, -np.inf)
    for f0 in (50.0, 60.0):
        excl = band.copy()
        for k in range(1, 7):
            excl &= ~(np.abs(fr - k * f0) <= 5.0)
        med = np.median(psd[excl]) if excl.any() else 0.0
        sel = np.abs(fr - f0) <= HUM_SEARCH_HZ
        if not sel.any() or med <= 0:
            continue
        pk_i = np.flatnonzero(sel)[np.argmax(psd[sel])]
        db = 10 * np.log10(psd[pk_i] / med)
        if db > best[1]:
            best = (float(fr[pk_i]), float(db), float(med))
    if best[0] is None:
        return None, None, None, None
    hum_freq, hum_db, med = best[0], best[1], best[2]

    harm = 0.0
    for k in range(2, 7):
        sel = np.abs(fr - k * hum_freq) <= HUM_HARM_HZ
        if sel.any():
            harm += psd[sel].max()
    hum_harm_db = float(10 * np.log10(harm / (5 * med) + 1e-12)) if med > 0 else None

    # Wow proxy A: hum-line drift across >=1 s quiet runs (only if hum present).
    drift = None
    if hum_db > 10:
        freqs = []
        for a, b in runs:
            if b - a < config.ANALYSIS_SR:            # need >= 1 s
                continue
            seg = x[a:b] * np.hanning(b - a)
            nfft = 65536
            spec = np.abs(np.fft.rfft(seg, nfft))
            frr = np.fft.rfftfreq(nfft, 1 / config.ANALYSIS_SR)
            sel = np.abs(frr - hum_freq) <= HUM_HARM_HZ
            idx = np.flatnonzero(sel)
            if len(idx) < 3:
                continue
            p = idx[np.argmax(spec[idx])]
            if 0 < p < len(spec) - 1:                 # parabolic interpolation
                a0, a1, a2 = spec[p - 1], spec[p], spec[p + 1]
                den = a0 - 2 * a1 + a2
                dp = 0.5 * (a0 - a2) / den if den != 0 else 0.0
                freqs.append(frr[p] + dp * (frr[1] - frr[0]))
        if len(freqs) >= 3:
            fa = np.array(freqs)
            drift = float(1200 * np.std(np.log2(fa / np.median(fa))))
    return hum_freq, hum_db, hum_harm_db, drift


def envelope_metrics(x):
    """Dropouts / pumping / per-block floors from the 20 ms RMS envelope."""
    rms = F.short_time_rms(x, config.ANALYSIS_SR,
                           frame_ms=RDB_FRAME_MS, hop_ms=RDB_HOP_MS)
    rdb = 20 * np.log10(rms + 1e-12)
    if len(rdb) < 50:
        return 0.0, None, []
    active = rdb > rdb.max() - VAD_DB

    # Dropouts/skips (KZZ43-verified signature): hard-edged silence gaps
    # embedded in speech that fall BELOW the recording's PAUSE FLOOR. During
    # natural pauses and stop closures the broadcast chain keeps transmitting
    # noise (the pause floor); a recorder buffer skip cuts to near-digital
    # silence, well under it. The pause floor is the MEDIAN of non-active
    # frames — robust even when skips are frequent enough to own the p5 (the
    # failure mode of a global-percentile floor). Requiring active speech
    # within 150 ms on both sides rejects encoder-gated silence inside long
    # pauses.
    nonact = rdb[~active]
    pause_floor = (float(np.median(nonact)) if len(nonact) >= 20
                   else rdb.max() - VAD_DB - 10.0)
    # Event rules (calibrated on KZZ43-vs-KAD94 gap instrumentation):
    #   - deep: min level > DROP_DEPTH_DB below the pause floor (KZZ43 skips
    #     run -19..-21; clean-file threshold wiggles sit at -12..-15)
    #   - 30-400 ms (10 ms wiggles and >1 s encoder-gated silences excluded)
    #   - not touching the window edge
    #   - speech activity within 500 ms on both sides (rejects gated silence
    #     inside long pauses)
    gap = rdb < pause_floor - DROP_FLOOR_DB
    lo_f = max(1, DROP_MIN_MS // RDB_HOP_MS)
    hi_f = DROP_MAX_MS // RDB_HOP_MS
    ctx = 500 // RDB_HOP_MS
    events, i = [], 0
    while i < len(gap):
        if gap[i]:
            j = i
            while j + 1 < len(gap) and gap[j + 1]:
                j += 1
            length = j - i + 1
            deep = rdb[i:j + 1].min() < pause_floor - DROP_DEPTH_DB
            edge_free = i > 0 and j < len(gap) - 1
            pre_ok = active[max(0, i - ctx):i].any()
            post_ok = active[j + 1:j + 1 + ctx].any()
            if (lo_f <= length <= hi_f and deep and edge_free
                    and pre_ok and post_ok):
                events.append((i + j) / 2.0)
            i = j + 1
        else:
            i += 1
    total_min = len(rdb) * RDB_HOP_MS / 60000.0
    drop_per_min = len(events) / total_min if total_min > 0.05 else 0.0

    # The hard skip signature is PERIODICITY (KZZ43 gaps tick every ~2.0 s —
    # a recorder buffer cycle). Ultra-clean direct recordings gate whole
    # natural pauses to digital silence, which passes every per-event test
    # (KAD94), but natural pauses follow speech rhythm — never metronomic.
    drop_periodic = 0
    if len(events) >= 4:
        iv = np.diff(events) * RDB_HOP_MS / 1000.0
        med_iv = float(np.median(iv))
        mad_iv = float(np.median(np.abs(iv - med_iv)))
        if 0.5 <= med_iv <= 10.0 and mad_iv / (med_iv + 1e-9) < 0.25:
            drop_periodic = 1

    # Pumping: spread of the 1 s moving average of active-frame levels.
    pump = None
    act_db = rdb[active]
    if len(act_db) >= 200:
        kern = np.ones(100) / 100.0
        env = np.convolve(act_db, kern, mode="valid")
        pump = float(np.percentile(env, 95) - np.percentile(env, 5))

    # Per-5 s block noise floors (p10), pooled by the caller across windows.
    # Clamped to max-80 dB, and digital-silence blocks (recorder pauses,
    # floor at/below the clamp) are skipped — a paused recorder is not an
    # unstable noise floor.
    rdb_c = np.maximum(rdb, rdb.max() - 80.0)
    bl = 5000 // RDB_HOP_MS
    floors = []
    for i in range(0, len(rdb_c) - bl + 1, bl):
        f = float(np.percentile(rdb_c[i:i + bl], 10))
        if f > rdb.max() - 75.0:
            floors.append(f)
    return float(drop_per_min), drop_periodic, pump, floors


def window_metrics(x):
    """All DSP metrics for one decoded window."""
    m = {}
    P = stft_power(x)
    fr = np.fft.rfftfreq(NF, 1 / config.ANALYSIS_SR)
    e = P.sum(1)

    # Tone guard: NWR files carry 1050 Hz warning tones + SAME (FSK) bursts.
    # A frame whose energy concentrates in one 3-bin spectral line is a tone,
    # not speech — exclude from the speech pool so SNR/bandwidth grade the
    # speech, not the tone. (Quiet pool unaffected: tones are loud.)
    band = (fr >= 300) & (fr <= 4000)
    Pb = P[:, band]
    line = np.array([Pb[i, j - 1:j + 2].sum() if 0 < (j := int(np.argmax(Pb[i])))
                     < Pb.shape[1] - 1 else Pb[i, j]
                     for i in range(len(Pb))])
    tone = (line / (P.sum(1) + 1e-20)) > TONE_FRAC
    m["tone_pct"] = float(tone.mean() * 100)

    sp_t, qt_t = np.percentile(e, SPEECH_PCT), np.percentile(e, QUIET_PCT)
    sp_f, qt_f = P[(e >= sp_t) & ~tone], P[e <= qt_t]
    if len(sp_f) < 5 or len(qt_f) == 0:
        return None
    sp, si = sp_f.sum(1).mean(), qt_f.sum(1).mean()
    m["snr_db"] = float(10 * np.log10(sp / (si + 1e-12)))
    m["noise_floor_db"] = float(10 * np.log10(si / (e.max() + 1e-12)))

    hi = (fr >= 4000) & (fr < 8000)
    m["hf_speech_pct"] = float(sp_f[:, hi].sum() / sp_f.sum() * 100)
    m["hf_silence_pct"] = float(qt_f[:, hi].sum() / qt_f.sum() * 100)

    S = 10 * np.log10(sp_f.mean(0) + 1e-20)
    smooth = np.convolve(S, np.ones(5) / 5.0, mode="same")
    plat_sel = (fr >= 300) & (fr <= 3000)
    plateau = float(np.median(S[plat_sel]))
    above = np.flatnonzero(smooth >= plateau - BW_DROP_DB)
    m["bandwidth_hz"] = float(fr[above[-1]]) if len(above) else 0.0

    # Clipping at the ABSOLUTE full-scale rail, measured TWICE:
    #   clip_*        — raw, any sample. Catches hot recordings whose loud
    #                   content (often the SAME/1050 Hz bursts) rails. This is
    #                   a "suspect for human ears" flag + fit_listen penalty,
    #                   NOT a hard gate: ear-perfect WNG644 rails its tones.
    #   speech_clip_* — tone/SAME frames excluded (mask dilated +-3 frames for
    #                   burst attack/decay edges). Speech-band clipping that
    #                   would corrupt formant/F0 work. Calibration: 0 on all
    #                   10 verified refs — audible WXM71-style speech
    #                   distortion leaves NO measurable rail/crest/HF trace
    #                   after the recording chain (documented limitation).
    def rail_metrics(xs):
        near = np.abs(xs) >= CLIP_RAIL
        idx = np.flatnonzero(near)
        runs = 0
        if len(idx):
            splits = np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1)
            runs = sum(1 for s in splits if len(s) >= CLIP_RUN_MIN)
        h, _ = np.histogram(np.abs(xs), bins=200, range=(0.0, 1.0))
        base = np.median(h[-10:-1])
        pile = float(h[-1] / base) if base > 0 else \
            (float(h[-1]) if h[-1] else 0.0)
        rpm = runs / (len(xs) / config.ANALYSIS_SR / 60.0)
        return float(near.mean()), rpm, pile

    m["clip_rate"], m["clip_runs_per_min"], m["clip_pileup"] = rail_metrics(x)
    same_frac = P[:, (fr >= 1300) & (fr <= 2300)].sum(1) / (P.sum(1) + 1e-20)
    nonspeech = tone | (same_frac > 0.5)
    nonspeech = np.convolve(nonspeech.astype(int), np.ones(7), "same") > 0
    keep = np.ones(len(x), bool)
    for i in np.flatnonzero(nonspeech):
        keep[i * HOP:i * HOP + NF] = False
    xs = x[keep] if keep.sum() >= config.ANALYSIS_SR else x
    m["speech_clip_rate"], _, m["speech_clip_pileup"] = rail_metrics(xs)
    m["dc_offset"] = float(abs(x.mean()) / (np.sqrt((x ** 2).mean()) + 1e-12))

    # Skip/glitch detector: spectral-flux spikes. KZZ43-style "skipping"
    # (chunk jumps/repeats) makes frame-to-frame spectra jump discontinuously
    # at rates far above natural speech onsets (76/min vs ~0 on clean files).
    mag = np.sqrt(P)
    fnum = np.abs(np.diff(mag, axis=0)).sum(1)
    fden = mag[1:].sum(1) + mag[:-1].sum(1) + 1e-12
    flux = fnum / fden
    fmed = np.median(flux)
    fmad = np.median(np.abs(flux - fmed)) + 1e-9
    n_spike = int((flux > fmed + FLUX_SPIKE_MAD * fmad).sum())
    m["flux_spikes_per_min"] = n_spike / (len(x) / config.ANALYSIS_SR / 60.0)

    hum_freq, hum_db, hum_harm_db, drift = hum_metrics(x, e, qt_t)
    m["hum_freq"], m["hum_db"] = hum_freq, hum_db
    m["hum_harm_db"], m["hum_drift_cents"] = hum_harm_db, drift

    runs = quiet_sample_runs(e, qt_t, len(x))
    xq = np.concatenate([x[a:b] for a, b in runs]) if runs else np.array([])
    if len(xq) >= 4096:
        frw, psd = welch(xq, fs=config.ANALYSIS_SR,
                         nperseg=min(8192, len(xq) // 2))
        num = psd[(frw >= 5) & (frw <= 45)].sum()
        den = psd[(frw >= 300) & (frw <= 3000)].sum()
        m["rumble_db"] = float(10 * np.log10(num / (den + 1e-20) + 1e-20))
    else:
        m["rumble_db"] = None

    (m["dropout_per_min"], m["drop_periodic"],
     m["pump_db"], m["_floors"]) = envelope_metrics(x)
    return m


# ============================ cue trackability ==============================

def lpc_formants(x8k, voiced_10ms):
    """(formant_frame_frac, f1_jitter_hz, f2_jitter_hz) via order-10 LPC on
    voiced 25 ms frames at a 10 ms hop."""
    fl = LPC_SR * LPC_FRAME_MS // 1000
    hop = LPC_SR * LPC_HOP_MS // 1000
    xe = np.empty_like(x8k)
    xe[0] = x8k[0]
    xe[1:] = x8k[1:] - 0.97 * x8k[:-1]
    win = np.hanning(fl)
    n = 1 + max(0, (len(xe) - fl) // hop)
    tracks, n_voiced, n_ok = [], 0, 0
    for i in range(n):
        if i >= len(voiced_10ms) or not voiced_10ms[i]:
            tracks.append(None)
            continue
        n_voiced += 1
        seg = xe[i * hop:i * hop + fl] * win
        ac = np.correlate(seg, seg, mode="full")[fl - 1:fl + LPC_ORDER]
        if ac[0] <= 0:
            tracks.append(None)
            continue
        try:
            a = solve_toeplitz((ac[:LPC_ORDER], ac[:LPC_ORDER]), ac[1:])
        except Exception:
            tracks.append(None)
            continue
        roots = np.roots(np.concatenate(([1.0], -a)))
        roots = roots[roots.imag > 0]
        fhz = np.angle(roots) * LPC_SR / (2 * np.pi)
        bw = -(LPC_SR / np.pi) * np.log(np.abs(roots) + 1e-12)
        keep = np.sort(fhz[(fhz >= FORMANT_LO_HZ) & (fhz <= FORMANT_HI_HZ)
                           & (bw < FORMANT_MAX_BW)])
        if len(keep) >= 2:
            n_ok += 1
            tracks.append((keep[0], keep[1]))
        else:
            tracks.append(None)
    if n_voiced == 0:
        return None, None, None
    d1, d2 = [], []
    prev = None
    for t in tracks:
        if t is not None and prev is not None:
            d1.append(abs(t[0] - prev[0]))
            d2.append(abs(t[1] - prev[1]))
        prev = t
    return (n_ok / n_voiced,
            float(np.median(d1)) if d1 else None,
            float(np.median(d2)) if d2 else None)


def process_cue(cue, seg_dir):
    """Slice (if needed) + pyworld + LPC one cue. Returns a cue_quality dict."""
    cue_id, audio_path, start_ms, end_ms, speaker = cue
    out = {"cue_id": cue_id, "audio_path": audio_path, "speaker": speaker,
           "seg_path": None, "dur_ms": None, "rms": None,
           "pw_voiced_frac": None, "pw_oct_jump_rate": None,
           "pw_f0_med_hz": None, "formant_frame_frac": None,
           "f1_jitter_hz": None, "f2_jitter_hz": None,
           "int_gap_frac": None, "int_gap_events": None}
    seg = seg_dir / f"{cue_id}.wav"
    if not seg.exists():
        if not ffmpeg_slice(audio_path, start_ms, end_ms, str(seg)):
            return out
    import soundfile as sf
    try:
        x, sr = sf.read(str(seg), dtype="float64")
    except Exception:
        return out
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = F.energy_trim(x, sr)
    if len(x) < sr // 4:
        return out
    out["seg_path"] = str(seg)
    out["dur_ms"] = int(1000 * len(x) / sr)
    out["rms"] = float(np.sqrt((x ** 2).mean()))

    # Cue-interior deep gaps: frames > 45 dB below the cue peak, inside a
    # continuous TTS utterance (first/last 100 ms excluded). Natural v4
    # word gaps ride the channel noise ~25-35 dB down; a recorder skip cuts
    # far deeper. Median across a file's cues is the per-file skip evidence
    # (KZZ43 0.13 vs clean <=0.05 on the calibration set).
    rdb_cue = 20 * np.log10(F.short_time_rms(x, sr, frame_ms=20, hop_ms=10)
                            + 1e-12)
    core = rdb_cue[10:-10]
    if len(core) >= 30:
        deep = core < core.max() - CUE_GAP_DB
        out["int_gap_frac"] = float(deep.mean())
        ev, i = 0, 0
        while i < len(deep):
            if deep[i]:
                j = i
                while j + 1 < len(deep) and deep[j + 1]:
                    j += 1
                if j - i + 1 >= 3:
                    ev += 1
                i = j + 1
            else:
                i += 1
        out["int_gap_events"] = ev

    ceil = F.F0_CEIL if speaker == config.TARGET_SPEAKER else F0_CEIL_WIDE
    f0, t = pw.harvest(x, sr, f0_floor=F.F0_FLOOR, f0_ceil=ceil,
                       frame_period=F.FRAME_PERIOD_MS)
    f0_raw = pw.stonemask(x, f0, t, sr)
    rms = F.short_time_rms(x, sr)                      # 5 ms hop, matches f0
    L = min(len(f0_raw), len(rms))
    f0_raw, rms = f0_raw[:L], rms[:L]
    act = rms > ACT_REL * (rms.max() or 1.0)
    if act.sum() >= 10:
        out["pw_voiced_frac"] = float((f0_raw[act] > 0).mean())
    # Octave jumps on the RAW track (clean_f0_octave hides them by design).
    v_idx = np.flatnonzero(f0_raw > 0)
    if len(v_idx) >= 10:
        consec = v_idx[1:][np.diff(v_idx) == 1]
        if len(consec) >= 5:
            st = 12 * np.abs(np.log2(f0_raw[consec] / f0_raw[consec - 1]))
            out["pw_oct_jump_rate"] = float((st > OCT_JUMP_ST).mean())
    f0_clean = F.clean_f0_octave(f0_raw, rms)
    voiced = f0_clean > 0
    if voiced.sum() >= 5:
        out["pw_f0_med_hz"] = float(np.median(f0_clean[voiced]))
    np.save(seg_dir / f"{cue_id}.pw.npy", f0_clean)     # 5 ms grid, stage 3

    # LPC formant proxy on voiced frames (5 ms pyworld grid -> 10 ms LPC hop).
    x8 = resample_poly(x, 1, 2)
    voiced_10 = voiced[::2]
    fff, j1, j2 = lpc_formants(x8, voiced_10)
    out["formant_frame_frac"] = fff
    out["f1_jitter_hz"], out["f2_jitter_hz"] = j1, j2
    return out


# =============================== per-file worker ============================

def scan_file(audio_path, dur_ms, cues, cue_src, n_windows):
    """Worker: windowed DSP + cue trackability for one recording."""
    res = {"audio_path": audio_path, "error": None, "cues": [],
           "cue_src": cue_src}
    try:
        dur_s = (dur_ms or 0) / 1000.0
        wins = []
        with tempfile.TemporaryDirectory() as td:
            if dur_s and dur_s < WIN_S * 3:
                positions = [0.0]
                span = dur_s if dur_s > 0 else WIN_S
            else:
                positions = list(WIN_POS[:n_windows])
                span = WIN_S
            for p in positions:
                x = decode_window(audio_path, p * dur_s, span, td)
                if x is not None:
                    m = window_metrics(x)
                    if m:
                        wins.append(m)
        if not wins:
            res["error"] = "no_decodable_window"
            return res
        agg = {}
        med_keys = ("snr_db", "noise_floor_db", "bandwidth_hz",
                    "hf_speech_pct", "hf_silence_pct", "dc_offset",
                    "hum_freq", "hum_db", "hum_harm_db", "hum_drift_cents",
                    "rumble_db", "tone_pct")
        max_keys = ("clip_rate", "clip_runs_per_min", "clip_pileup",
                    "speech_clip_rate", "speech_clip_pileup",
                    "flux_spikes_per_min", "dropout_per_min", "drop_periodic",
                    "pump_db")
        for k in med_keys:
            vals = [w[k] for w in wins if w.get(k) is not None]
            agg[k] = float(np.median(vals)) if vals else None
        for k in max_keys:
            vals = [w[k] for w in wins if w.get(k) is not None]
            agg[k] = float(max(vals)) if vals else None
        floors = [f for w in wins for f in w["_floors"]]
        agg["nf_stability_db"] = (float(np.percentile(floors, 95)
                                        - np.percentile(floors, 5))
                                  if len(floors) >= 3 else None)
        agg["n_windows"] = len(wins)
        res["agg"] = agg

        if cues:
            seg_dir = SEGS_DIR / hashlib.sha1(
                audio_path.encode("utf-8")).hexdigest()[:12]
            seg_dir.mkdir(parents=True, exist_ok=True)
            for cue in cues:
                res["cues"].append(process_cue(cue, seg_dir))
    except Exception as ex:
        res["error"] = f"{type(ex).__name__}: {ex}"
    return res


# ================================== main ====================================

def pick_cues(con, audio_path, per_file):
    """Deterministic cue sample for one file: [Tom] era, 1.5-6 s, spread by
    start time; fallback tom_any -> any speaker. Returns (rows, cue_src)."""
    tiers = [
        ("tom_era", "speaker=? AND year BETWEEN ? AND ?",
         (config.TARGET_SPEAKER, config.ERA_MIN_YEAR, config.ERA_MAX_YEAR)),
        ("tom_any", "speaker=?", (config.TARGET_SPEAKER,)),
        ("any", "1=1", ()),
    ]
    for src, cond, params in tiers:
        rows = con.execute(
            f"SELECT id, audio_path, start_ms, end_ms, speaker FROM cues "
            f"WHERE audio_path=? AND {cond} AND dur_ms BETWEEN ? AND ? "
            f"ORDER BY start_ms",
            (audio_path, *params, CUE_MIN_MS, CUE_MAX_MS)).fetchall()
        if rows:
            stride = max(1, len(rows) // per_file)
            return rows[::stride][:per_file], src
    return [], None


def upsert(con, res):
    agg = res.get("agg") or {}
    cues = [c for c in res["cues"] if c["seg_path"]]
    med = lambda k: (float(np.median(v))
                     if (v := [c[k] for c in cues if c[k] is not None]) else None)
    # Wow proxy: ROBUST (MAD-scaled) spread of per-cue F0 medians in cents.
    # std is poisoned by single pyworld octave-sag cues (WXL59_TOR(1):
    # std 181 vs MAD 68); true tape wow wanders every cue (WXM56: MAD 207).
    f0_meds = [c["pw_f0_med_hz"] for c in cues if c["pw_f0_med_hz"]]
    drift = None
    if len(f0_meds) >= 3:
        lg = np.log2(np.array(f0_meds) / np.median(f0_meds))
        drift = float(1200 * 1.4826 * np.median(np.abs(lg - np.median(lg))))
    con.execute(
        """INSERT OR REPLACE INTO file_quality
           (audio_path, scanned_utc, n_windows, snr_db, noise_floor_db,
            bandwidth_hz, hf_speech_pct, hf_silence_pct, clip_rate,
            clip_runs_per_min, clip_pileup, speech_clip_rate,
            speech_clip_pileup, tone_pct, flux_spikes_per_min,
            dc_offset, hum_freq, hum_db, hum_harm_db,
            hum_drift_cents, rumble_db, dropout_per_min, drop_periodic,
            pump_db, nf_stability_db, n_cues_sampled, cue_src, pw_voiced_frac,
            pw_oct_jump_rate, f0_med_hz, f0_med_drift_cents,
            formant_frame_frac, f1_jitter_hz, f2_jitter_hz,
            cue_gap_frac, cue_gap_events, error)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (res["audio_path"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
         agg.get("n_windows"), agg.get("snr_db"), agg.get("noise_floor_db"),
         agg.get("bandwidth_hz"), agg.get("hf_speech_pct"),
         agg.get("hf_silence_pct"), agg.get("clip_rate"),
         agg.get("clip_runs_per_min"), agg.get("clip_pileup"),
         agg.get("speech_clip_rate"), agg.get("speech_clip_pileup"),
         agg.get("tone_pct"), agg.get("flux_spikes_per_min"),
         agg.get("dc_offset"),
         agg.get("hum_freq"), agg.get("hum_db"), agg.get("hum_harm_db"),
         agg.get("hum_drift_cents"), agg.get("rumble_db"),
         agg.get("dropout_per_min"), agg.get("drop_periodic"),
         agg.get("pump_db"),
         agg.get("nf_stability_db"), len(cues), res["cue_src"],
         med("pw_voiced_frac"), med("pw_oct_jump_rate"),
         med("pw_f0_med_hz"), drift, med("formant_frame_frac"),
         med("f1_jitter_hz"), med("f2_jitter_hz"),
         med("int_gap_frac"),
         sum(c["int_gap_events"] or 0 for c in cues), res["error"]))
    for c in res["cues"]:
        con.execute(
            """INSERT OR REPLACE INTO cue_quality
               (cue_id, audio_path, seg_path, speaker, dur_ms, rms,
                pw_voiced_frac, pw_oct_jump_rate, pw_f0_med_hz,
                formant_frame_frac, f1_jitter_hz, f2_jitter_hz,
                int_gap_frac, int_gap_events, crepe_done)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
            (c["cue_id"], c["audio_path"], c["seg_path"], c["speaker"],
             c["dur_ms"], c["rms"], c["pw_voiced_frac"],
             c["pw_oct_jump_rate"], c["pw_f0_med_hz"],
             c["formant_frame_frac"], c["f1_jitter_hz"], c["f2_jitter_hz"],
             c["int_gap_frac"], c["int_gap_events"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true",
                    help="re-scan files already in file_quality")
    ap.add_argument("--calibrate", action="store_true",
                    help="scan only the 10 user-verified reference files")
    ap.add_argument("--cues-per-file", type=int, default=6)
    ap.add_argument("--windows", type=int, default=3)
    ap.add_argument("--no-cues", action="store_true",
                    help="DSP half only (smoke test)")
    args = ap.parse_args()

    config.ensure_dirs()
    SEGS_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH)
    con.executescript(SCHEMA)
    con.commit()

    if args.calibrate:
        files = []
        for pat, verdict in CAL_REFS:
            row = con.execute(
                "SELECT audio_path, probed_dur_ms FROM audio_files "
                "WHERE basename LIKE ? AND present=1", (pat,)).fetchone()
            if row:
                files.append(row)
            else:
                print(f"WARN: calibration ref not found: {pat}")
        args.force = True
    else:
        files = con.execute(
            "SELECT audio_path, probed_dur_ms FROM audio_files "
            "WHERE present=1 ORDER BY audio_path").fetchall()
    if not args.force:
        done = {r[0] for r in con.execute(
            "SELECT audio_path FROM file_quality WHERE error IS NULL")}
        files = [f for f in files if f[0] not in done]
    if args.limit:
        files = files[:args.limit]
    print(f"Scanning {len(files)} files "
          f"({'calibrate' if args.calibrate else 'full'}, "
          f"cues={'off' if args.no_cues else args.cues_per_file})")

    jobs = []
    for audio_path, dur_ms in files:
        cues, src = ([], None) if args.no_cues else \
            pick_cues(con, audio_path, args.cues_per_file)
        jobs.append((audio_path, dur_ms, cues, src))

    n_err = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(scan_file, ap_, dm, cu, src, args.windows): ap_
                for ap_, dm, cu, src in jobs}
        pending = []
        for fut in tqdm(as_completed(futs), total=len(futs), desc="scan"):
            res = fut.result()
            if res["error"]:
                n_err += 1
            pending.append(res)
            if len(pending) >= 25:
                for r in pending:
                    upsert(con, r)
                con.commit()
                pending = []
        for r in pending:
            upsert(con, r)
        con.commit()

    n = con.execute("SELECT COUNT(*) FROM file_quality").fetchone()[0]
    nc = con.execute("SELECT COUNT(*) FROM cue_quality").fetchone()[0]
    print(f"\nfile_quality rows: {n}   cue_quality rows: {nc}   "
          f"errors this run: {n_err}")
    con.close()


if __name__ == "__main__":
    main()
