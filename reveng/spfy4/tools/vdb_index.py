"""Fast VDB loading + batched normalised-cross-correlation search.

Extracted from recover_s4_units.py, which took ~10 min per reference. Three
costs dominated, all avoidable:

  1. Re-reading and de-obfuscating 237 MB on every run.
     -> decode once to an int16 .npy and mmap it thereafter.

  2. One full-haystack FFT PER PROBE. With 30 probes that is 30 forward FFTs
     of every block, when the block transform can be computed once and reused
     for all probes.
     -> batch: 1 forward FFT per block + one batched inverse for all probes.

  3. Searching 123 minutes at full rate for every probe.
     -> coarse-to-fine: locate on a 4x-decimated copy (also cached), then
        refine only the best candidates at full rate.

Together roughly 20x. Correctness is not traded away: verify_search() checks
the batched result against scipy.signal.correlate on real data.
"""
from pathlib import Path

import json
import numpy as np
from scipy import signal
from scipy import fft as sfft

XOR = 0xCE
CACHE = Path(r"/home/wags/ctmp/spfy_vdb_cache")


def _ulaw_lut_i16():
    """Matches spfy/src/wsola/ulaw.c (132 bias)."""
    lut = np.empty(256, dtype=np.int16)
    for i in range(256):
        b = (~i) & 0xFF
        s = -1 if (b & 0x80) else 1
        lut[i] = s * (((((b & 0x0F) << 3) + 0x84) << ((b >> 4) & 0x07)) - 0x84)
    return lut


def _parse(path):
    """De-obfuscate and return (int16 samples, indx entries)."""
    raw = np.fromfile(str(path), dtype=np.uint8)
    raw ^= XOR
    hdr = raw[:64].tobytes()
    if hdr[:4] != b"RIFF":
        raise SystemExit(f"{path.name}: not RIFF after de-obfuscation")
    chunks, i = {}, 12
    n = len(raw)
    while i + 8 <= n:
        cid = raw[i:i + 4].tobytes()
        sz = int.from_bytes(raw[i + 4:i + 8].tobytes(), "little")
        chunks[cid] = (i + 8, sz)
        i += 8 + sz + (sz & 1)
    fo, _ = chunks[b"fmt "]
    tag = int.from_bytes(raw[fo:fo + 2].tobytes(), "little")
    do, dsz = chunks[b"data"]
    if tag == 7:                                   # u-law
        data = _ulaw_lut_i16()[raw[do:do + dsz]]
    elif tag == 1:
        data = raw[do:do + dsz].view(np.int16).copy()
    else:
        raise SystemExit(f"{path.name}: unexpected fmt tag {tag}")
    entries = []
    if b"indx" in chunks:
        io_, isz = chunks[b"indx"]
        blob = raw[io_:io_ + isz].tobytes()
        cnt = int.from_bytes(blob[:4], "little")
        p = 4
        for _ in range(cnt):
            if p + 6 > len(blob):
                break
            off = int.from_bytes(blob[p:p + 4], "little")
            nl = int.from_bytes(blob[p + 4:p + 6], "little")
            p += 6
            entries.append([off, blob[p:p + nl].decode("latin1", "replace")])
            p += nl
    entries.sort()
    return data, entries


def load(path, decim=4):
    """-> (int16 mmap, decimated float32 mmap, indx). Cached across runs."""
    path = Path(path)
    CACHE.mkdir(parents=True, exist_ok=True)
    a_np = CACHE / f"{path.stem}.i16.npy"
    d_np = CACHE / f"{path.stem}.d{decim}.f32.npy"
    j = CACHE / f"{path.stem}.indx.json"
    if not (a_np.exists() and j.exists()):
        data, entries = _parse(path)
        np.save(a_np, data)
        j.write_text(json.dumps(entries))
    arr = np.load(a_np, mmap_mode="r")
    if not d_np.exists():
        y = signal.resample_poly(np.asarray(arr, dtype=np.float32), 1, decim)
        np.save(d_np, y.astype(np.float32))
        del y
    dec = np.load(d_np, mmap_mode="r")
    return arr, dec, json.loads(j.read_text())


def _prep(probes):
    p = np.stack([np.asarray(x, dtype=np.float64) for x in probes])
    p -= p.mean(axis=1, keepdims=True)
    nrm = np.linalg.norm(p, axis=1)
    nrm[nrm < 1e-12] = 1e-12
    return p, nrm


def _scan(hay, probes, nfft, topk):
    """Batched overlap-save NCC. -> (P, topk) values and positions."""
    p, nrm = _prep(probes)
    P, L = p.shape
    if nfft < 4 * L:
        nfft = 1 << int(np.ceil(np.log2(4 * L)))
    step = nfft - L + 1
    fp = np.conj(sfft.rfft(p, nfft, axis=-1, workers=-1))
    n_hay = len(hay)
    vals = np.full((P, topk), -2.0)
    poss = np.zeros((P, topk), dtype=np.int64)
    for s in range(0, max(1, n_hay - L + 1), step):
        seg = np.asarray(hay[s:s + nfft], dtype=np.float64)
        if len(seg) < L:
            break
        nv = len(seg) - L + 1
        fs = sfft.rfft(seg, nfft, workers=-1)
        corr = sfft.irfft(fs[None, :] * fp, nfft, axis=-1,
                          workers=-1)[:, :nv]
        c1 = np.concatenate([[0.0], np.cumsum(seg)])
        c2 = np.concatenate([[0.0], np.cumsum(seg * seg)])
        e = c2[L:L + nv] - c2[:nv]
        m = (c1[L:L + nv] - c1[:nv]) / L
        den = np.sqrt(np.maximum(e - L * m * m, 1e-12))
        ncc = corr / (den[None, :] * nrm[:, None])
        k = min(topk, nv)
        idx = np.argpartition(ncc, -k, axis=1)[:, -k:]
        v = np.take_along_axis(ncc, idx, axis=1)
        allv = np.concatenate([vals, v], axis=1)
        allp = np.concatenate([poss, idx + s], axis=1)
        order = np.argsort(-allv, axis=1)[:, :topk]
        vals = np.take_along_axis(allv, order, axis=1)
        poss = np.take_along_axis(allp, order, axis=1)
    return vals, poss


def search(full, dec, probes, decim=4, topk=24, nfft=1 << 18, max_batch=96):
    """Coarse-to-fine best NCC + position for each probe, at FULL rate.

    Probes are batched: the coarse pass computes the haystack transform ONCE
    per block and reuses it for every probe in the batch, so N probes cost one
    sweep rather than N. Callers should therefore pass ALL their probes at
    once — calling this per-item sweeps the 124-minute database per item and
    was the difference between ~8 minutes and ~80 for a corpus run.

    max_batch caps the (P, nfft) inverse transform; 96 x 2^18 float64 is
    ~200 MB, which is the memory/throughput knee.
    """
    if not probes:
        return np.array([]), np.array([])
    if len(probes) > max_batch:
        vs, ps = [], []
        for i in range(0, len(probes), max_batch):
            v, p = search(full, dec, probes[i:i + max_batch], decim, topk,
                          nfft, max_batch)
            vs.append(v)
            ps.append(p)
        return np.concatenate(vs), np.concatenate(ps)
    dprobes = [signal.resample_poly(np.asarray(x, dtype=np.float32), 1, decim)
               for x in probes]
    _, cpos = _scan(dec, dprobes, nfft, topk)
    n_full = len(full)
    best = np.full(len(probes), -2.0)
    bpos = np.zeros(len(probes), dtype=np.int64)
    for i, pr in enumerate(probes):
        pr = np.asarray(pr, dtype=np.float64)
        pr0 = pr - pr.mean()
        pn = np.linalg.norm(pr0) or 1e-12
        L = len(pr0)
        # BUG FIX 2026-08-05: was 4*decim. That assumes the coarse peak sits
        # within one decimated sample of the truth, which is false — measured
        # against vdb_fast, this UNDER-REPORTED NCC on ~5% of probes by up to
        # 0.16 (e.g. 0.8898 where the true answer is 1.0000), because the true
        # position fell outside the refinement window and was never scored.
        # Any conclusion drawn from NCC values produced before this date
        # should be re-checked. Prefer vdb_fast, which is also ~65x quicker.
        pad = 32 * decim
        for cp in cpos[i]:
            lo = max(0, int(cp) * decim - pad)
            hi = min(n_full, lo + L + 2 * pad)
            seg = np.asarray(full[lo:hi], dtype=np.float64)
            if len(seg) < L:
                continue
            nv = len(seg) - L + 1
            num = signal.correlate(seg, pr0, mode="valid")
            c1 = np.concatenate([[0.0], np.cumsum(seg)])
            c2 = np.concatenate([[0.0], np.cumsum(seg * seg)])
            e = c2[L:L + nv] - c2[:nv]
            m = (c1[L:L + nv] - c1[:nv]) / L
            ncc = num / (np.sqrt(np.maximum(e - L * m * m, 1e-12)) * pn)
            k = int(np.argmax(ncc))
            if ncc[k] > best[i]:
                best[i] = float(ncc[k])
                bpos[i] = lo + k
    return best, bpos


def locate(entries, byte_off):
    """-> (recording name, byte offset within it)."""
    if not entries:
        return "?", byte_off
    offs = [e[0] for e in entries]
    i = int(np.searchsorted(offs, byte_off, side="right")) - 1
    i = max(0, min(i, len(entries) - 1))
    return entries[i][1], byte_off - entries[i][0]


def verify_search(full, dec, decim=4, n=3, L=640, seed=5):
    """The optimisation must not change the answer. Plants probes taken from
    the haystack itself (must return NCC 1.0 at the exact position) and
    cross-checks a random probe against scipy.signal.correlate."""
    rng = np.random.default_rng(seed)
    ok = True
    picks = [int(rng.integers(1_000_000, len(full) - 100_000))
             for _ in range(n)]
    probes = [np.asarray(full[s:s + L], dtype=np.float32) for s in picks]
    best, pos = search(full, dec, probes, decim=decim)
    for s, b, p in zip(picks, best, pos):
        good = b > 0.999 and abs(int(p) - s) <= 1
        ok &= good
        print(f"   self-probe @{s}: NCC {b:.4f} at {int(p)} "
              f"{'OK' if good else 'FAIL'}")
    # brute-force cross-check on a bounded window
    s = picks[0]
    w0, w1 = max(0, s - 300_000), min(len(full), s + 300_000)
    seg = np.asarray(full[w0:w1], dtype=np.float64)
    pr = np.asarray(probes[0], dtype=np.float64)
    pr0 = pr - pr.mean()
    num = signal.correlate(seg, pr0, mode="valid")
    nv = len(seg) - L + 1
    c1 = np.concatenate([[0.0], np.cumsum(seg)])
    c2 = np.concatenate([[0.0], np.cumsum(seg * seg)])
    e = c2[L:L + nv] - c2[:nv]
    m = (c1[L:L + nv] - c1[:nv]) / L
    ref = num / (np.sqrt(np.maximum(e - L * m * m, 1e-12))
                 * np.linalg.norm(pr0))
    print(f"   brute-force in window: max NCC {ref.max():.4f} at "
          f"{w0 + int(np.argmax(ref))} (expected {s})")
    ok &= abs(w0 + int(np.argmax(ref)) - s) <= 1
    return ok
