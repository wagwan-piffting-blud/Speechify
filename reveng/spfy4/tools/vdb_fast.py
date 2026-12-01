"""GPU VDB unit search — v2. Same answers as vdb_index, far quicker.

vdb_index re-transformed the haystack for EVERY probe batch: 12,211 probes in
batches of 96 meant ~127 sweeps x 57 block FFTs = ~7,200 large transforms of
the same unchanging data. Two changes:

  1. PRECOMPUTE the decimated haystack's block FFTs and normalisation
     denominators ONCE (~120 MB). Every batch afterwards is multiply +
     inverse only. This is the big win and it applies on CPU too.
  2. Run it on the GPU when torch+CUDA are present. The coarse pass is pure
     batched FFT, which is what a GPU is for.

Requires the CREPE venv for GPU (/home/wags/ctmp/spfy4_crepe_venv has torch cu126 and
a 4070 Ti Super); falls back to scipy/CPU automatically elsewhere, so it is
safe to import from the plain analysis venv. Never installs or upgrades
torch — see the standing note about not disturbing that venv.

    from vdb_fast import VdbSearcher
    s = VdbSearcher(r"...\\tom8.vdb")
    best, pos = s.search(probes)              # tqdm progress by default
    s.verify()                                # self-test before trusting it
"""
from pathlib import Path

import numpy as np
from scipy import signal as _sig

try:
    from tqdm import tqdm
except ImportError:                                   # progress is optional
    def tqdm(it, **kw):
        return it

try:
    import torch
    _HAS_TORCH = True
except ImportError:
    torch = None
    _HAS_TORCH = False

import vdb_index as vx                                # loading + indx reuse

# ⚠⚠ ABSOLUTE FLOOR ON THE NCC DENOMINATOR -- do not put this back to 1e-12.
#
# NCC is num/(sigma_hay * sigma_probe) and cannot exceed 1. With a 1e-12
# variance floor (1e-6 after the sqrt), a near-silent haystack window divides a
# small numerator by ~1e-6 and produces enormous values: measured **max 1934.6,
# with 1108 positions above 1.0** on a single 22 s encoded block. Those
# impossible scores fill the coarse stage's top-k and evict the true position
# before the fine stage ever rescores it.
#
# It only bites when the HAYSTACK is lossy-coded. Clean audio has true digital
# silence, so the numerator is exactly 0 there and 0/1e-6 is still 0 -- which is
# why searches against the clean .vdb looked healthy while every self-match
# against encoded recordings collapsed (`selfmatch_test.py` reported 0.3129
# where ground truth was 0.9924).
#
# 32.0 RMS is ~-60 dBFS: far below any speech, far above codec noise in
# silence. Real speech windows are orders of magnitude above it, so this cannot
# suppress a genuine match -- it only stops silence from outranking one.
SIL_FLOOR_RMS = 32.0


class VdbSearcher:
    """Batched normalised-cross-correlation search over a voice database."""

    def __init__(self, vdb_path, decim=4, nfft=1 << 18, probe_len=320,
                 device="auto", verbose=True):
        """probe_len is the FULL-RATE probe length in samples (40 ms @ 8 kHz
        = 320); the coarse pass uses probe_len//decim."""
        self.decim = decim
        self.nfft = nfft
        self.plen = probe_len
        self.clen = max(8, probe_len // decim)
        self.full, self.dec, self.entries = vx.load(vdb_path, decim=decim)
        if device == "auto":
            device = ("cuda" if _HAS_TORCH and torch.cuda.is_available()
                      else "cpu")
        self.device = device
        self.verbose = verbose
        self._prep()

    # ---------------------------------------------------------------- prep
    def _prep(self):
        """Block FFTs + energy denominators for the decimated haystack."""
        n, L, nf = len(self.dec), self.clen, self.nfft
        step = nf - L + 1
        starts = list(range(0, max(1, n - L + 1), step))
        self.starts = starts
        if self.verbose:
            print(f"[vdb_fast] {self.device}: precomputing {len(starts)} "
                  f"block transforms over {n/2000/60:.0f} min "
                  f"(decim {self.decim})", flush=True)

        fb, den = [], []
        it = tqdm(starts, desc="precompute", disable=not self.verbose,
                  unit="blk")
        for s in it:
            seg = np.asarray(self.dec[s:s + nf], dtype=np.float32)
            nv = max(0, len(seg) - L + 1)
            if nv <= 0:
                fb.append(None)
                den.append(None)
                continue
            c1 = np.concatenate([[0.0], np.cumsum(seg.astype(np.float64))])
            c2 = np.concatenate([[0.0], np.cumsum(seg.astype(np.float64) ** 2)])
            e = c2[L:L + nv] - c2[:nv]
            m = (c1[L:L + nv] - c1[:nv]) / L
            d = np.sqrt(np.maximum(e - L * m * m, 0.0))
            d = np.maximum(d, SIL_FLOOR_RMS * np.sqrt(L)).astype(np.float32)
            if self.device == "cuda":
                t = torch.from_numpy(seg).cuda()
                fb.append(torch.fft.rfft(t, nf))
                den.append(torch.from_numpy(d).cuda())
            else:
                from scipy import fft as sfft
                fb.append(sfft.rfft(seg, nf, workers=-1))
                den.append(d)
        self.fblocks, self.dens = fb, den
        if self.verbose and self.device == "cuda":
            print(f"[vdb_fast] VRAM in use: "
                  f"{torch.cuda.memory_allocated()/1e9:.2f} GB", flush=True)

    # -------------------------------------------------------------- search
    def search(self, probes, topk=24, batch=None, progress=True):
        """-> (best NCC, best position) per probe, at FULL rate."""
        if not len(probes):
            return np.array([]), np.array([])
        if batch is None:
            batch = 512 if self.device == "cuda" else 96
        out_v = np.empty(len(probes), dtype=np.float64)
        out_p = np.empty(len(probes), dtype=np.int64)
        rng = range(0, len(probes), batch)
        for i in tqdm(rng, desc="search", disable=not progress, unit="batch"):
            grp = probes[i:i + batch]
            cpos = self._coarse(grp, topk)
            v, p = self._fine(grp, cpos)
            out_v[i:i + len(grp)] = v
            out_p[i:i + len(grp)] = p
        return out_v, out_p

    def _coarse(self, probes, topk):
        """Top-k candidate positions per probe, on the decimated haystack."""
        L, nf = self.clen, self.nfft
        # One resample over the whole batch. The per-probe Python loop this
        # replaces left the GPU idle behind a single core -- measured 40% GPU
        # / 38% CPU on a 24-thread box. resample_poly is N-D aware, so an
        # equal-length batch is one call; ragged input keeps the old path.
        if len({len(x) for x in probes}) == 1:
            arr = np.asarray(probes, dtype=np.float32)
            dp = _sig.resample_poly(arr, 1, self.decim, axis=1)[:, :L]
        else:
            dp = np.stack([_sig.resample_poly(np.asarray(x, np.float32), 1,
                                              self.decim)[:L] for x in probes])
        dp = dp - dp.mean(axis=1, keepdims=True)
        nrm = np.linalg.norm(dp, axis=1)
        nrm[nrm < 1e-12] = 1e-12
        P = len(dp)
        if self.device == "cuda":
            t = torch.from_numpy(dp).cuda()
            fp = torch.conj(torch.fft.rfft(t, nf))
            nrm_t = torch.from_numpy(nrm.astype(np.float32)).cuda()
            bestv = torch.full((P, topk), -2.0, device="cuda")
            bestp = torch.zeros((P, topk), dtype=torch.long, device="cuda")
            for fbk, d, s in zip(self.fblocks, self.dens, self.starts):
                if fbk is None:
                    continue
                corr = torch.fft.irfft(fbk.unsqueeze(0) * fp, nf,
                                       dim=-1)[:, :d.numel()]
                ncc = corr / (d.unsqueeze(0) * nrm_t.unsqueeze(1))
                k = min(topk, ncc.shape[1])
                v, idx = torch.topk(ncc, k, dim=1)
                allv = torch.cat([bestv, v], 1)
                allp = torch.cat([bestp, idx + s], 1)
                bestv, order = torch.topk(allv, topk, dim=1)
                bestp = torch.gather(allp, 1, order)
            return bestp.cpu().numpy()
        from scipy import fft as sfft
        fp = np.conj(sfft.rfft(dp, nf, axis=-1, workers=-1))
        bestv = np.full((P, topk), -2.0)
        bestp = np.zeros((P, topk), dtype=np.int64)
        for fbk, d, s in zip(self.fblocks, self.dens, self.starts):
            if fbk is None:
                continue
            corr = sfft.irfft(fbk[None, :] * fp, nf, axis=-1,
                              workers=-1)[:, :len(d)]
            ncc = corr / (d[None, :] * nrm[:, None])
            k = min(topk, ncc.shape[1])
            idx = np.argpartition(ncc, -k, axis=1)[:, -k:]
            v = np.take_along_axis(ncc, idx, axis=1)
            allv = np.concatenate([bestv, v], 1)
            allp = np.concatenate([bestp, idx + s], 1)
            o = np.argsort(-allv, axis=1)[:, :topk]
            bestv = np.take_along_axis(allv, o, 1)
            bestp = np.take_along_axis(allp, o, 1)
        return bestp

    def _fine(self, probes, cpos):
        """Exact NCC at full rate around each coarse candidate.

        `pad` must be generous. It was 4*decim (16 samples), which assumes the
        coarse peak is within one decimated sample of the truth. It is not:
        the coarse pass runs in float32 on the GPU, and a self-probe landed 60
        samples out with the true position never re-examined — NCC 0.9239
        where it should have been 1.0000. Widening the window recovers those
        cases at negligible cost (a few hundred samples per candidate), and
        the fine stage is exact, so nothing is lost by searching wider.

        ✝ DO NOT THREAD THIS LOOP. It looks like the obvious hot spot -- topk
        correlations per probe -- but measured on 400 probes it is only 0.56 s
        serial, and a 24-thread ThreadPoolExecutor made it 1.43 s (0.4x): the
        per-probe arrays are small enough that scipy holds the GIL and thread
        overhead dominates. The real cost is `_coarse`, which sweeps the whole
        haystack; spend effort on batch size there instead.
        """
        best = np.full(len(probes), -2.0)
        bpos = np.zeros(len(probes), dtype=np.int64)
        pad = 32 * self.decim

        for i, pr in enumerate(probes):
            p0 = np.asarray(pr, dtype=np.float64)
            p0 = p0 - p0.mean()
            pn = np.linalg.norm(p0) or 1e-12
            L = len(p0)
            for cp in cpos[i]:
                lo = max(0, int(cp) * self.decim - pad)
                hi = min(len(self.full), lo + L + 2 * pad)
                seg = np.asarray(self.full[lo:hi], dtype=np.float64)
                if len(seg) < L:
                    continue
                nv = len(seg) - L + 1
                num = _sig.correlate(seg, p0, mode="valid")
                c1 = np.concatenate([[0.0], np.cumsum(seg)])
                c2 = np.concatenate([[0.0], np.cumsum(seg * seg)])
                e = c2[L:L + nv] - c2[:nv]
                m = (c1[L:L + nv] - c1[:nv]) / L
                den = np.sqrt(np.maximum(e - L * m * m, 0.0))
                ncc = num / (np.maximum(den, SIL_FLOOR_RMS * np.sqrt(L)) * pn)
                k = int(np.argmax(ncc))
                if ncc[k] > best[i]:
                    best[i] = float(ncc[k])
                    bpos[i] = lo + k
        return best, bpos

    # -------------------------------------------------------------- checks
    def locate(self, byte_off):
        return vx.locate(self.entries, byte_off)

    def verify(self, n=3, seed=5):
        """Probes cut from the haystack must return NCC 1.0 at their exact
        position. Run this before trusting any result — a fast wrong answer
        is worse than a slow right one."""
        rng = np.random.default_rng(seed)
        picks = [int(rng.integers(1_000_000, len(self.full) - 100_000))
                 for _ in range(n)]
        probes = [np.asarray(self.full[s:s + self.plen], dtype=np.float32)
                  for s in picks]
        best, pos = self.search(probes, progress=False)
        ok = True
        for s, b, p in zip(picks, best, pos):
            good = b > 0.999 and abs(int(p) - s) <= 1
            ok &= good
            print(f"   self-probe @{s}: NCC {b:.4f} at {int(p)} "
                  f"{'OK' if good else 'FAIL'}")
        return ok
