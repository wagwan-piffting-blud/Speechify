"""Channel-robust VDB unit matching via CMVN log-mel features.

Waveform NCC recovers units beautifully from CLEAN references (0.95-0.99) and
collapses off-air (median 0.812, nothing above 0.95), which confines it to the
two clean recordings on hand. A convolutional channel is ADDITIVE in the
log-spectral domain, so subtracting the per-utterance mean should remove it --
making the 1,576 corpus cues usable.

Caveat this must be tested against, not assumed: waveform NCC at 0.98 is
effectively a fingerprint, whereas 40 ms of log-mel is only ~4 frames and may
not uniquely identify a position among 123 minutes of the same speaker. So
this ladder runs first:

  SELF   a VDB chunk matched in the VDB      -> must be exact
  OURS   our render, whose units are known   -> must find them
  CLEAN  the clean reference, where waveform NCC already gave the answer
         -> must AGREE with it
  OFFAIR only meaningful if all three pass

NB the earlier CMVN work failed at a different task (separating S3 from S4
renders, 5.5% on its validation gate). That does not carry over to locating a
known utterance in a known database.
"""
from pathlib import Path

import numpy as np
from scipy import fft as sfft
from scipy import signal

CACHE = Path(r"/home/wags/ctmp/spfy_vdb_cache")
SR = 8000
NFFT = 256
HOP = 80          # 10 ms
NMEL = 40


def _mel_fb(sr=SR, nfft=NFFT, nmel=NMEL, fmin=50, fmax=3800):
    def hz2mel(f):
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel2hz(m):
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    pts = mel2hz(np.linspace(hz2mel(fmin), hz2mel(fmax), nmel + 2))
    bins = np.floor((nfft + 1) * pts / sr).astype(int)
    fb = np.zeros((nmel, nfft // 2 + 1), dtype=np.float32)
    for i in range(nmel):
        a, b, c = bins[i], bins[i + 1], bins[i + 2]
        if b == a:
            b = a + 1
        if c == b:
            c = b + 1
        fb[i, a:b] = (np.arange(a, b) - a) / max(1, b - a)
        fb[i, b:c] = (c - np.arange(b, c)) / max(1, c - b)
    return fb


FB = _mel_fb()
WIN = np.hanning(NFFT).astype(np.float32)


def logmel(x, frames_per_block=8192):
    """-> (n_frames, NMEL) float32 log-mel.

    Blocks by FRAME, not by sample. Chunking by samples with a step that is
    not a multiple of HOP leaves frames off the uniform grid at every chunk
    boundary, so frame*HOP stops equalling the sample position -- which showed
    up as the self-test landing a consistent +400..+530 ms late. Here frame f
    always covers samples [f*HOP, f*HOP+NFFT).
    """
    x = np.asarray(x, dtype=np.float32)
    total = (len(x) - NFFT) // HOP + 1
    if total <= 0:
        return np.zeros((0, NMEL), np.float32)
    out = []
    for f0 in range(0, total, frames_per_block):
        n = min(frames_per_block, total - f0)
        idx = (np.arange(NFFT)[None, :]
               + HOP * np.arange(f0, f0 + n)[:, None])
        fr = x[idx] * WIN
        p = np.abs(sfft.rfft(fr, NFFT, axis=-1, workers=-1)) ** 2
        out.append(np.log(p @ FB.T + 1e-10).astype(np.float32))
    return np.concatenate(out)


def cmvn(f):
    """Per-utterance mean+variance normalisation -- this is what removes the
    channel."""
    if len(f) < 2:
        return f
    m = f.mean(axis=0, keepdims=True)
    s = f.std(axis=0, keepdims=True) + 1e-6
    return (f - m) / s


def vdb_features(vdb_path, samples):
    """Cached CMVN log-mel for the whole database."""
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / f"{Path(vdb_path).stem}.logmel{NMEL}.f32.npy"
    if not p.exists():
        f = logmel(np.asarray(samples, dtype=np.float32) / 32768.0)
        np.save(p, cmvn(f))
    return np.load(p, mmap_mode="r")


def match(vfeat, probe_feat, topk=1, chunk=1 << 19):
    """Slide `probe_feat` over `vfeat`, scoring by normalised correlation
    summed over mel bands. -> [(score, frame_index), ...] best first."""
    q = np.asarray(probe_feat, dtype=np.float32)
    t = len(q)
    if t < 2 or len(vfeat) < t:
        return []
    q = q - q.mean(axis=0, keepdims=True)
    qn = np.linalg.norm(q)
    if qn < 1e-9:
        return []
    nf = len(vfeat)
    scores = np.full(nf - t + 1, -2.0, dtype=np.float32)
    step = chunk - t
    for s in range(0, nf - t + 1, step):
        blk = np.asarray(vfeat[s:s + chunk], dtype=np.float32)
        nv = len(blk) - t + 1
        if nv <= 0:
            break
        num = np.zeros(nv, dtype=np.float64)
        for d in range(blk.shape[1]):
            num += signal.correlate(blk[:, d], q[:, d], mode="valid",
                                    method="fft")
        c1 = np.concatenate([np.zeros((1, blk.shape[1])), np.cumsum(blk, 0)])
        c2 = np.concatenate([np.zeros((1, blk.shape[1])),
                             np.cumsum(blk.astype(np.float64) ** 2, 0)])
        e = (c2[t:t + nv] - c2[:nv]).sum(1)
        m = (c1[t:t + nv] - c1[:nv])
        e -= (m ** 2).sum(1) / t
        scores[s:s + nv] = np.maximum(
            scores[s:s + nv], num / (np.sqrt(np.maximum(e, 1e-9)) * qn))
    k = min(topk, len(scores))
    idx = np.argpartition(scores, -k)[-k:]
    idx = idx[np.argsort(-scores[idx])]
    return [(float(scores[i]), int(i)) for i in idx]


def probe_features(x, sr, start_s, dur_s):
    """CMVN log-mel of one window, normalised against the WHOLE utterance so
    the channel estimate uses all available audio."""
    x = np.asarray(x, dtype=np.float32)
    if sr != SR:
        g = np.gcd(int(sr), SR)
        x = signal.resample_poly(x, SR // g, int(sr) // g)
    f = cmvn(logmel(x))
    a = int(start_s * SR / HOP)
    b = int((start_s + dur_s) * SR / HOP)
    return f[a:b]
