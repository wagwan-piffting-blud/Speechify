"""Recover the vendor's join cost from the voice's own join table.
The table lists ~1.6M unit pairs with their cost. In the DLL's live ("edge frames") mode the same quantity is
   cost = JOIN_COST_WEIGHT * d + JOIN_COST_OFFSET
   d    = 2 D(L.end, R.start) + D(L.end, (R-1).end) + D((L+1).start, R.start)
   D    = w0 |f0a - f0b| (both voiced) + sum_k w_k (a_k - b_k)^2
on boundary frames we do not have. If the vendor's frame is any LINEAR function of a log-mel spectrum taken at the
unit edge (cepstra are), then D = pitch term + (x - y)' M (x - y) for one unknown symmetric matrix M, and the table
cost is linear in M: ordinary least squares on the listed pairs recovers it. Fitted on 80% of the pairs, scored on
the rest, for several ways of placing the frame.
  MTCUF_DATA=/home/wags/Documents/mtcuf/data python jc_recover.py [--pairs 600000] [--mel 20] [--save PREFIX]"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import paths, voicedb  # noqa: E402

from rank_fit import Voice  # noqa: E402
from tom_choice import VD, arg  # noqa: E402

SR = 8000


def mel_bank(nmel, nfft):
    mel = lambda f: 2595 * np.log10(1 + f / 700)  # noqa: E731
    inv = lambda m: 700 * (10 ** (m / 2595) - 1)  # noqa: E731
    pts = inv(np.linspace(mel(60), mel(3900), nmel + 2))
    bins = np.fft.rfftfreq(nfft, 1 / SR)
    fb = np.zeros((nmel, len(bins)), np.float32)
    for m in range(nmel):
        lo, c, hi = pts[m], pts[m + 1], pts[m + 2]
        fb[m] = np.clip(np.minimum((bins - lo) / (c - lo), (hi - bins) / (hi - c)), 0, None)
    return fb


def frames_at(x, centres, win, nmel):
    """log-mel of a Hamming frame centred on each sample index."""
    nfft = 256 if win <= 256 else 512
    fb = mel_bank(nmel, nfft)
    w = np.hamming(win).astype(np.float32)
    out = np.empty((len(centres), nmel), np.float32)
    off = np.arange(win) - win // 2
    for a in range(0, len(centres), 20000):
        idx = np.clip(centres[a:a + 20000, None] + off[None, :], 0, len(x) - 1)
        seg = x[idx] * w
        spec = np.abs(np.fft.rfft(seg, nfft, axis=1)).astype(np.float32) ** 2
        out[a:a + 20000] = np.log(spec @ fb.T + 1e-8)
    return out


def main():
    n_pairs, nmel = int(arg("--pairs", 600000)), int(arg("--mel", 20))
    vo = Voice(VD)
    n = vo.n
    st, du, _, _ = voicedb.units()
    st, du = st[:n].astype(np.int64), du[:n].astype(np.int64)
    x = np.memmap(paths.TOM8, np.float32, "r")
    has = (st >= 0) & (du > 0) & (st + du <= len(x))
    zi = np.flatnonzero((vo.cells_a >= 0) & (vo.cells_a < n) & (vo.cells_b == 0))
    zr = vo.cells_a[zi]
    zl = zi - vo.rows[zr]
    zk = (zl >= 0) & (zl < n)
    zl, zr = zl[zk], zr[zk]
    print(f"listed pairs with cost exactly 0: {len(zl)}; right unit is the next unit of the table {100 * np.mean(zr == zl + 1):.1f}%, same recording "
          f"{100 * np.mean(vo.file_idx[zl] == vo.file_idx[zr]):.1f}%, same phone on both {100 * np.mean(vo.phone_center[zl] == vo.phone_center[zr]):.1f}%, "
          f"both without pitch {100 * np.mean((vo.f0_end[zl] == 0) & (vo.f0_start[zr] == 0)):.1f}%", flush=True)
    ci = np.flatnonzero((vo.cells_a >= 0) & (vo.cells_a < n) & (vo.cells_b < 900) & (vo.cells_b > 0.2))
    right = vo.cells_a[ci]
    left = ci - vo.rows[right]
    ok = (left >= 0) & (left < n - 1) & (right >= 1)
    left, right, cell = left[ok], right[ok], vo.cells_b[ci][ok]
    ok = has[left] & has[right] & has[left + 1] & has[right - 1]
    left, right, cell = left[ok], right[ok], cell[ok]
    rng = np.random.default_rng(0)
    pick = rng.permutation(len(left))[:n_pairs]
    L, R, y = left[pick], right[pick], cell[pick].astype(np.float64)
    test = rng.random(len(L)) < 0.2
    print(f"{len(left)} listed pairs with audio on all four units; using {len(L)} ({int(test.sum())} kept aside). table cost: min {y.min():.3f}, "
          f"median {np.median(y):.3f}, 90th percentile {np.percentile(y, 90):.3f}", flush=True)
    f0s, f0e = vo.f0_start.astype(np.float64), vo.f0_end.astype(np.float64)

    def g(a, b):
        return np.where((a > 0) & (b > 0), np.abs(a - b), 0.0)
    pitch = 2 * g(f0e[L], f0s[R]) + g(f0e[L], f0e[R - 1]) + g(f0s[L + 1], f0s[R])
    voiced = 2.0 * ((f0e[L] > 0) & (f0s[R] > 0)) + ((f0e[L] > 0) & (f0e[R - 1] > 0)) + ((f0s[L + 1] > 0) & (f0s[R] > 0))
    iu = np.triu_indices(nmel)
    mult = np.where(iu[0] == iu[1], 1.0, 2.0).astype(np.float32)

    def quad(d):
        return d[:, iu[0]] * d[:, iu[1]] * mult

    def design(S, E_, diag=False):
        """S, E_: start / end frames per unit (n, nmel)."""
        parts = []
        for a in range(0, len(L), 50000):
            l, r = L[a:a + 50000], R[a:a + 50000]
            d1, d2, d3 = E_[l] - S[r], E_[l] - E_[r - 1], S[l + 1] - S[r]
            q = (2 * d1 ** 2 + d2 ** 2 + d3 ** 2) if diag else (2 * quad(d1) + quad(d2) + quad(d3))
            parts.append(np.c_[q, pitch[a:a + 50000], voiced[a:a + 50000], np.ones(len(l))].astype(np.float32))
        return np.concatenate(parts)

    def fit(X, name):
        A = X[~test].astype(np.float64)
        mu, sd = A.mean(0), A.std(0) + 1e-9
        sd[-1] = 1.0
        mu[-1] = 0.0
        An = (A - mu) / sd
        w = np.linalg.solve(An.T @ An + 1e-3 * len(An) * np.eye(An.shape[1]) * 1e-3, An.T @ y[~test])
        p = ((X[test].astype(np.float64) - mu) / sd) @ w
        r = np.corrcoef(p, y[test])[0, 1]
        within = np.mean(np.abs(p - y[test]) <= 0.25 * y[test])
        print(f"   {name:58} correlation on kept-aside pairs {r:.3f}   within 25% of the table value {100 * within:.1f}%", flush=True)
        return r, w, mu, sd

    base = np.c_[pitch, voiced, np.ones(len(L))].astype(np.float32)
    fit(base, "pitch bytes of the unit table only")
    best = (0, None)
    for win, where in ((160, "centred on the edge"), (160, "just inside the unit"), (80, "just inside the unit"), (240, "centred on the edge"),
                       (80, "centred on the edge")):
        o = 0 if where.startswith("centred") else win // 2
        S = frames_at(x, np.where(has, st + o, 0), win, nmel)
        E_ = frames_at(x, np.where(has, st + du - o, 0), win, nmel)
        dct = np.cos(np.pi / nmel * (np.arange(nmel) + 0.5)[None, :] * np.arange(nmel)[:, None]).astype(np.float32)
        fit(design(S @ dct.T[:, :13] if False else (S @ dct.T)[:, :nmel], (E_ @ dct.T)[:, :nmel], diag=True), f"{win / 8:.0f} ms frame {where}, one weight per cepstral number")
        r, w, mu, sd = fit(design(S, E_), f"{win / 8:.0f} ms frame {where}, full matrix on {nmel} mel bands")
        if r > best[0]:
            best = (r, (win, where, w, mu, sd, S, E_))
    if arg("--save", "") and best[1]:
        win, where, w, mu, sd, S, E_ = best[1]
        np.savez(arg("--save", ""), win=win, where=where, w=w, mu=mu, sd=sd, S=S, E=E_, nmel=nmel)
        print(f"best recipe saved to {arg('--save', '')}: {win / 8:.0f} ms {where}, correlation {best[0]:.3f}")


if __name__ == "__main__":
    main()
