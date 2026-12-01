"""Trace concatenative TTS audio into a recording corpus: does a clip replay stretches of the corpus's recordings?
Log-mel (8 kHz, 40 bands 100-3800 Hz, 5 ms hop, per-recording/per-clip band means removed); every 100 ms window of
the clip (25 ms hop, speech only) is matched by Pearson correlation against every position in the corpus on the GPU.
A run is a chain of consecutive windows whose best matches sit in the same recording and advance by the clip's own
hop (+-1 frame), i.e. the clip plays that recording straight through. Shared recordings show long runs; a voice that
does not share them shows best matches scattered at random.
  python craig_trace.py hay WAV_DIR OUT.npz                 corpus features (one entry per WAV)
  python craig_trace.py match OUT.json HAY.npz [HAY.npz ...] -- CLIP ...
CLIP is a WAV path, or cue:<id> for a corpus.db cue (decoded from its audio with ffmpeg)."""
import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio
from scipy.signal import resample_poly
from tqdm import tqdm

SR = 8000
HOP = 40
W = 20            # frames per window (100 ms)
QHOP = 5          # frames between query windows (25 ms)
NMEL = 40
CHUNK = 1 << 18
DB = "file:/mnt/d/__crs/corpus.db?mode=ro"
DEV = "cuda"
MEL = torchaudio.transforms.MelSpectrogram(sample_rate=SR, n_fft=256, win_length=200, hop_length=HOP, f_min=100,
                                           f_max=3800, n_mels=NMEL, power=2.0).to(DEV)


def to8k(x, sr):
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != SR:
        g = np.gcd(sr, SR)
        x = resample_poly(x, SR // g, sr // g)
    return x.astype(np.float32)


def logmel(x):
    if len(x) < 256:
        return np.zeros((0, NMEL), np.float32), np.zeros(0, np.float32)
    with torch.no_grad():
        m = MEL(torch.from_numpy(x).to(DEV))
        lm = torch.log(m + 1e-6).T                      # frames x bands
        energy = lm.mean(dim=1)
        lm = lm - lm.mean(dim=0, keepdim=True)
    return lm.cpu().numpy(), energy.cpu().numpy()


def load_wav(p):
    x, sr = sf.read(str(p), dtype="float32", always_2d=False)
    return to8k(x, sr)


def load_cue(cid):
    c = sqlite3.connect(DB, uri=True)
    path, s, e, spk = c.execute("select audio_path, start_ms, end_ms, speaker from cues where id=?", (cid,)).fetchone()
    p = path.replace("D:\\", "/mnt/d/").replace("\\", "/")
    if not Path(p).exists():
        hit = [f for f in Path(p).parent.iterdir() if f.name.lower() == Path(p).name.lower()]
        p = str(hit[0]) if hit else p
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{s / 1000:.3f}", "-t", f"{(e - s) / 1000:.3f}", "-i", p,
                          "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy(), {"audio": p, "start_ms": s, "end_ms": e, "speaker": spk}


def cmd_hay(wav_dir, out):
    files = sorted(Path(wav_dir).glob("*.wav"))
    with ThreadPoolExecutor(12) as ex:
        audio = list(tqdm(ex.map(load_wav, files), total=len(files), desc="read"))
    feats, starts, n = [], [], 0
    for x in tqdm(audio, desc="logmel"):
        lm, _ = logmel(x)
        starts.append(n)
        feats.append(lm.astype(np.float16))
        n += len(lm)
    starts.append(n)
    np.savez(out, feats=np.concatenate(feats), starts=np.array(starts, dtype=np.int64),
             names=np.array([f.stem for f in files]))
    print(f"{len(files)} recordings, {n} frames ({n * HOP / SR / 3600:.2f} h) -> {out}")


class Hay:
    def __init__(self, path):
        z = np.load(path)
        self.name = Path(path).stem
        self.names = z["names"]
        self.starts = z["starts"]
        h = torch.from_numpy(z["feats"].astype(np.float32)).to(DEV)
        self.n = h.shape[0]
        self.h = h.T.unsqueeze(0).contiguous()        # 1 x bands x frames
        s1 = torch.cumsum(torch.nn.functional.pad(h.sum(dim=1), (1, 0)).double(), 0)
        s2 = torch.cumsum(torch.nn.functional.pad((h * h).sum(dim=1), (1, 0)).double(), 0)
        m = W * NMEL
        ws1, ws2 = s1[W:] - s1[:-W], s2[W:] - s2[:-W]
        self.den = torch.sqrt(torch.clamp(ws2 - ws1 * ws1 / m, min=1e-6)).float()
        fid = np.searchsorted(self.starts, np.arange(self.n - W + 1), side="right") - 1
        cross = (np.arange(self.n - W + 1) + W) > self.starts[fid + 1]
        self.den[torch.from_numpy(cross).to(DEV)] = float("inf")
        self.fid = fid

    def best(self, q):
        """q: nq x bands x W, zero-mean and unit-norm per window -> best r and position per window"""
        nq = q.shape[0]
        br = torch.full((nq,), -2.0, device=DEV)
        bp = torch.zeros(nq, dtype=torch.long, device=DEV)
        L = self.n - W + 1
        with torch.no_grad():
            for a in range(0, L, CHUNK):
                b = min(L, a + CHUNK)
                seg = self.h[:, :, a:b + W - 1]
                r = torch.nn.functional.conv1d(seg, q)[0] / self.den[a:b]
                v, i = r.max(dim=1)
                upd = v > br
                br[upd] = v[upd]
                bp[upd] = i[upd] + a
        return br.cpu().numpy(), bp.cpu().numpy()

    def where(self, p):
        f = self.fid[p]
        return str(self.names[f]), (p - self.starts[f]) * HOP / SR


def windows(lm, energy):
    n = len(lm)
    idx = [i for i in range(0, n - W + 1, QHOP) if energy[i:i + W].mean() > energy.max() - 6.0]
    q = np.stack([lm[i:i + W].T for i in idx]) if idx else np.zeros((0, NMEL, W), np.float32)
    q = q - q.mean(axis=(1, 2), keepdims=True)
    q = q / np.maximum(np.linalg.norm(q.reshape(len(q), -1), axis=1), 1e-6)[:, None, None]
    return idx, torch.from_numpy(q.astype(np.float32)).to(DEV)


def runs(idx, r, p, hay, rmin):
    """chains of windows (consecutive in the clip) whose best matches advance in step through one recording"""
    out, cur = [], []
    for k in range(len(idx)):
        ok = r[k] >= rmin
        if cur and ok:
            j = cur[-1]
            step = (idx[k] - idx[j]) // QHOP
            if step == 1 and hay.fid[p[k]] == hay.fid[p[j]] and abs(p[k] - p[j] - QHOP) <= 1:
                cur.append(k)
                continue
        if len(cur) >= 2:
            out.append(cur)
        cur = [k] if ok else []
    if len(cur) >= 2:
        out.append(cur)
    return out


def cmd_match(out, hays, clips, rmin=0.6):
    H = [Hay(h) for h in hays]
    res = []
    for c in tqdm(clips, desc="clips"):
        meta = {}
        if c.startswith("cue:"):
            try:
                x, meta = load_cue(int(c[4:]))
            except (subprocess.CalledProcessError, TypeError) as e:
                tqdm.write(f"{c}: skipped ({e})")
                continue
        else:
            x = load_wav(c)
        lm, energy = logmel(x)
        idx, q = windows(lm, energy)
        row = {"clip": c, "dur_s": round(len(x) / SR, 2), "n_win": len(idx), **meta}
        for hay in H:
            if not idx:
                row[hay.name] = None
                continue
            r, p = hay.best(q)
            ch = runs(idx, r, p, hay, rmin)
            in3 = sum(len(x) for x in ch if len(x) >= 3)
            in5 = sum(len(x) for x in ch if len(x) >= 5)
            top = sorted(ch, key=len, reverse=True)
            row[hay.name] = {
                "median_r": round(float(np.median(r)), 3),
                "cover3": round(in3 / len(idx), 3),
                "cover5": round(in5 / len(idx), 3),
                "longest_ms": (max(len(x) for x in ch) - 1) * QHOP * HOP * 1000 // SR + 100 if ch else 0,
                "top_runs": [{"rec": hay.where(p[x[0]])[0], "rec_s": round(hay.where(p[x[0]])[1], 3),
                              "clip_s": round(idx[x[0]] * HOP / SR, 3), "n": len(x),
                              "r": round(float(np.mean(r[x])), 3)} for x in top],
            }
        res.append(row)
        brief = "  ".join(f"{h.name}: cov3 {row[h.name]['cover3']:.2f} long {row[h.name]['longest_ms']}ms"
                          for h in H if row[h.name])
        tqdm.write(f"{c[-60:]:>60}  {brief}")
    Path(out).write_text(json.dumps(res, indent=1))


def main():
    if sys.argv[1] == "hay":
        cmd_hay(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "match":
        k = sys.argv.index("--")
        cmd_match(sys.argv[2], sys.argv[3:k], sys.argv[k + 1:])


if __name__ == "__main__":
    main()
