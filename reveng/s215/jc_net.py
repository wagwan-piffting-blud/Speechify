"""Learn the vendor's missing "edge frames" from the voice's own join table.
The DLL's live join mode (the one a 2.x-format voice would use: no cached table, a cost for ANY pair) is
   cost = JOIN_COST_WEIGHT * d + JOIN_COST_OFFSET
   d    = 2 D(L.end, R.start) + D(L.end, (R-1).end) + D((L+1).start, R.start)
   D    = pitch term + weighted squared difference of two edge frames
on per-unit edge frames no 3.0.5 voice ships. The join table holds that cost for 1.47 million pairs. Earlier: a linear
map of one log-mel frame at the edge reproduced it with correlation 0.60, a tree model on pair features 0.79.
Here: a small network turns the audio AROUND each edge (7 frames, 35 ms) into the hidden frame, trained so the formula
reproduces the table. Scored on pairs kept aside, and on pairs whose right-hand unit was never seen in training (the
case that matters: a cost for pairs the table does not list).
  MTCUF_DATA=/home/wags/Documents/mtcuf/data python jc_net.py [--dim 24] [--epochs 40] [--save FILE.npz]
A voice whose join table says nothing (CrysMara: every listed pair costs 1.0) cannot train this. It takes the network
trained on a voice that has a real table instead: the network is a function of the audio around an edge.
  ... jc_net.py --save-net NET.pt                              (on the voice with a real table)
  ... jc_net.py --apply-net NET.pt [--own-norm] --save FILE.npz   (on the other voice; --own-norm scales its
                                                                 audio features by its own mean and spread)"""
import sys

import numpy as np
import torch
import torch.nn as nn

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import paths, voicedb  # noqa: E402

from jc_recover import frames_at  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import VD, arg  # noqa: E402

OFFS = (-120, -80, -40, 0, 40, 80, 120)
NMEL = 20


class Edge(nn.Module):
    def __init__(self, n_in, dim):
        super().__init__()
        self.net = nn.Sequential(nn.Linear(n_in, 384), nn.GELU(), nn.Linear(384, 384), nn.GELU(), nn.Linear(384, dim))

    def forward(self, x):
        return self.net(x)


def main():
    dim, epochs = int(arg("--dim", 24)), int(arg("--epochs", 40))
    dev = "cuda"
    vo = Voice(VD)
    n = vo.n
    st, du, _, _ = voicedb.units()
    st, du = st[:n].astype(np.int64), du[:n].astype(np.int64)
    x = np.memmap(paths.TOM8, np.float32, "r")
    same_prev = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same_prev & (vo.flag_b != 0)
    ci = np.flatnonzero((vo.cells_a >= 0) & (vo.cells_a < n) & (vo.cells_b > 0.2) & (vo.cells_b < 900))
    R = vo.cells_a[ci]
    L = ci - vo.rows[R]
    ok = (L >= 0) & (L < n - 1) & (R > 0)
    L, R, cost = L[ok], R[ok], vo.cells_b[ci][ok].astype(np.float32)
    print(f"{len(cost)} listed pairs with a real cost (median {np.median(cost):.3f})", flush=True)

    def ctx(centres):
        f = np.concatenate([frames_at(x, centres + o, 160, NMEL) for o in OFFS], axis=1)
        return f
    fe = ctx(st + du)
    fs = ctx(st)
    mu, sd = fe.mean(0), fe.std(0) + 1e-6
    APPLY = arg("--apply-net", "")
    saved = torch.load(APPLY, map_location=dev, weights_only=False) if APPLY else None
    if saved and "--own-norm" not in sys.argv:
        mu, sd = saved["mu"], saved["sd"]
    if saved:
        dim = saved["dim"]
    pit =np.stack([vo.f0_start, vo.f0_mid, vo.f0_end], 1).astype(np.float32)
    voiced = (pit > 0).astype(np.float32)
    extra = np.c_[pit / 100.0, voiced, np.log1p(du)[:, None] / 6.0].astype(np.float32)
    Xe = torch.tensor(np.c_[(fe - mu) / sd, extra], device=dev)
    Xs = torch.tensor(np.c_[(fs - mu) / sd, extra], device=dev)
    f0e = torch.tensor(vo.f0_end.astype(np.float32), device=dev)
    f0s = torch.tensor(vo.f0_start.astype(np.float32), device=dev)
    contT = torch.tensor(cont, device=dev)
    rng = np.random.default_rng(0)
    held_units = rng.random(n) < 0.05
    grp = np.where(held_units[R], 2, np.where(rng.random(len(R)) < 0.1, 1, 0))
    Lt, Rt, Ct = (torch.tensor(a, device=dev) for a in (L, R, cost))
    idx = {g: torch.tensor(np.flatnonzero(grp == g), device=dev) for g in (0, 1, 2)}
    print(f"training pairs {len(idx[0])}, kept aside {len(idx[1])}, pairs whose right-hand unit is never trained on {len(idx[2])}", flush=True)
    net_e, net_s = Edge(Xe.shape[1], dim).to(dev), Edge(Xs.shape[1], dim).to(dev)
    scal = nn.Parameter(torch.tensor([0.0, 0.2, 0.0, 0.0, 0.0, 0.0], device=dev))
    opt = torch.optim.AdamW(list(net_e.parameters()) + list(net_s.parameters()) + [scal], lr=1e-3, weight_decay=1e-5)

    ENGINE = "--engine-form" in sys.argv

    def kern(a, b, fa, fb):
        v = ((fa > 20) & (fb > 20)).float()
        return ((a - b) ** 2).sum(1) + torch.nn.functional.softplus(scal[4]) / 10.0 * v * (fa - fb).abs()

    def predict(l, r):
        if ENGINE:
            # exactly the shape of spfy's edge_join_cost / the DLL's FUN_08e8ed20: three kernels, each with the pitch
            # term in dimension 0, neighbours taken as they sit in the unit table
            el, sr, er1, sl1 = net_e(Xe[l]), net_s(Xs[r]), net_e(Xe[r - 1]), net_s(Xs[l + 1])
            d = 2 * kern(el, sr, f0e[l], f0s[r]) + kern(el, er1, f0e[l], f0e[r - 1]) + kern(sr, sl1, f0s[r], f0s[l + 1])
            return torch.exp(scal[0]) * d + scal[1]
        el, sr = net_e(Xe[l]), net_s(Xs[r])
        er1 = net_e(Xe[r - 1])
        sl1 = net_s(Xs[l + 1])
        d = 2 * ((el - sr) ** 2).sum(1)
        c1, c2 = contT[r].float(), contT[l + 1].float()
        d = d + c1 * ((el - er1) ** 2).sum(1) + (1 - c1) * torch.nn.functional.softplus(scal[2])
        d = d + c2 * ((sl1 - sr) ** 2).sum(1) + (1 - c2) * torch.nn.functional.softplus(scal[3])
        both = ((f0e[l] > 0) & (f0s[r] > 0)).float()
        d = d + torch.nn.functional.softplus(scal[4]) * both * (f0e[l] - f0s[r]).abs() / 10.0
        d = d + torch.nn.functional.softplus(scal[5]) * ((f0e[l] > 0) != (f0s[r] > 0)).float()
        return torch.exp(scal[0]) * d + scal[1]

    def score(g):
        with torch.no_grad():
            out = torch.cat([predict(Lt[idx[g][a:a + 65536]], Rt[idx[g][a:a + 65536]]) for a in range(0, len(idx[g]), 65536)]).cpu().numpy()
        t = cost[idx[g].cpu().numpy()]
        return float(np.corrcoef(out, t)[0, 1]), float(np.mean(np.abs(out - t) <= 0.25 * t)), float(np.mean(np.abs(out - t)))

    B = 8192
    if saved:
        net_e.load_state_dict(saved["e"])
        net_s.load_state_dict(saved["s"])
        with torch.no_grad():
            scal.copy_(saved["scal"])
        epochs = 0
    steps = max(epochs * (len(idx[0]) // B), 1)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 2e-3, total_steps=steps)
    k = 0
    for ep in range(epochs):
        perm = idx[0][torch.randperm(len(idx[0]), device=dev)]
        for a in range(0, len(perm) - B + 1, B):
            b = perm[a:a + B]
            loss = torch.nn.functional.smooth_l1_loss(predict(Lt[b], Rt[b]), Ct[b], beta=0.2)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            k += 1
        if ep % 5 == 4 or ep == epochs - 1:
            r1, w1, m1 = score(1)
            r2, w2, m2 = score(2)
            print(f"epoch {ep + 1:3d}: kept-aside pairs correlation {r1:.3f}, within 25% {100 * w1:.1f}%, mean error {m1:.3f}   |   "
                  f"unseen right-hand units correlation {r2:.3f}, within 25% {100 * w2:.1f}%, mean error {m2:.3f}", flush=True)
    # does it extrapolate? a random UNLISTED pair of the same sounds should cost more than the listed ones
    with torch.no_grad():
        rr = torch.tensor(rng.integers(1, n - 1, 200000), device=dev)
        ll = torch.tensor(rng.integers(0, n - 2, 200000), device=dev)
        same = torch.tensor(vo.phone_center[ll.cpu().numpy()] == vo.phone_center[np.clip(rr.cpu().numpy() - 1, 0, n - 1)], device=dev)
        pr = predict(ll, rr)[same].cpu().numpy()
    print(f"random pairs (left unit of the same sound as the right unit's own predecessor, {len(pr)}): predicted cost median {np.median(pr):.2f}, "
          f"10th percentile {np.percentile(pr, 10):.2f}; listed pairs: median {np.median(cost):.2f}, 90th percentile {np.percentile(cost, 90):.2f}; "
          f"random pairs predicted cheaper than the listed median: {100 * np.mean(pr < np.median(cost)):.1f}%")
    if arg("--save-net", ""):
        torch.save({"e": net_e.state_dict(), "s": net_s.state_dict(), "scal": scal.detach(), "mu": mu, "sd": sd, "dim": dim},
                   arg("--save-net", ""))
        print(f"network saved to {arg('--save-net', '')}")
    with torch.no_grad():
        E = torch.cat([net_e(Xe[a:a + 65536]) for a in range(0, n, 65536)]).cpu().numpy()
        S = torch.cat([net_s(Xs[a:a + 65536]) for a in range(0, n, 65536)]).cpu().numpy()
    # needs no join table: a unit's end against the start of the unit that really followed it in the recording
    # should be closer than against the start of another unit of the same sound
    nxt = np.flatnonzero(cont[1:])
    nxt = nxt[rng.random(len(nxt)) < 100000 / max(len(nxt), 1)]
    order = np.lexsort((rng.random(n), vo.is_first_half, vo.phone_center))
    other = np.empty(n, np.int64)
    other[order] = np.roll(order, 1)
    alt = other[nxt + 1]
    fair = (vo.phone_center[alt] == vo.phone_center[nxt + 1]) & (vo.is_first_half[alt] == vo.is_first_half[nxt + 1]) & (alt != nxt + 1)
    d_real = ((E[nxt] - S[nxt + 1]) ** 2).sum(1)[fair]
    d_alt = ((E[nxt] - S[alt]) ** 2).sum(1)[fair]
    print(f"continuity check ({int(fair.sum())} unit ends): the unit that really followed is closer than another unit of the same sound "
          f"{100 * np.mean(d_real < d_alt):.1f}% of the time; median distance {np.median(d_real):.3f} against {np.median(d_alt):.3f}")
    if arg("--save", ""):
        np.savez(arg("--save", ""), end=E, start=S, scal=scal.detach().cpu().numpy())
        print(f"edge vectors for all {n} units saved to {arg('--save', '')}")
        if ENGINE and arg("--edge-out", ""):
            # spfy's edge file (spfy_edge_cache.c): "EDGE" n_units dim | gate scale join_w join_off | weights[dim] |
            # per unit: start frame[dim], end frame[dim]; dimension 0 is the pitch byte
            import struct
            sc = scal.detach().cpu().numpy().astype(np.float64)
            D = 1 + E.shape[1]
            fr = np.zeros((n, 2, D), np.float32)
            fr[:, 0, 0], fr[:, 0, 1:] = vo.f0_start, S
            fr[:, 1, 0], fr[:, 1, 1:] = vo.f0_end, E
            wts = np.ones(D, np.float32)
            wts[0] = np.logaddexp(0, sc[4]) / 10.0
            with open(arg("--edge-out", ""), "wb") as f:
                f.write(struct.pack("<III", 0x45474445, n, D))
                f.write(struct.pack("<ffff", 20.0, float(np.exp(sc[0])), 1.0, float(sc[1])))
                f.write(wts.tobytes())
                f.write(fr.tobytes())
            print(f"spfy edge file written to {arg('--edge-out', '')} ({n} units, {D} numbers per frame, pitch weight {wts[0]:.4f}, "
                  f"scale {np.exp(sc[0]):.4f}, offset {sc[1]:.3f})")


if __name__ == "__main__":
    main()
