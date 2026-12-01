"""The per-unit tables the learned selector reads, carried over to a voice built by tom_piece_build.py without
retraining what made them: the kept units keep their rows exactly, only the new units' rows are computed.
  edge vectors (jc_net.npz)   the network that made them was not saved, so two small networks of the same shape are
                              fitted to reproduce the kept units' vectors from the same inputs (audio around the
                              edge, pitch, length); their fit on kept units held aside is printed; the new units'
                              rows come from them
  unit_props.npy              pitch, voicing, length, spectral shape, edge directions, position labels: rebuilt by
                              target_probe.py's own rule; the rule is first checked against the kept units' stored
                              rows, then applied to the new units (edge directions use the OLD voice's projection)
  S215_VD=NEW_VOICE MTCUF_DATA=NEW_VOICE/mtcuf_data S215_ACOUSTIC=NEW_VOICE/acoustic.npy
  python voice_tables_extend.py SRC_VOICE SRC_JC.npz SRC_PROPS_DIR OUT_JC.npz OUT_PROPS_DIR
     OUT_PROPS_DIR gets every file of SRC_PROPS_DIR (links) except sd.npy, with the new unit_props.npy"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import paths, voicedb  # noqa: E402

from jc_net import NMEL, OFFS, Edge  # noqa: E402
from jc_recover import frames_at  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import ACOUSTIC, SP, VD  # noqa: E402


def main():
    src, src_jc, src_props, out_jc, out_props = (Path(x) for x in sys.argv[1:6])
    b2c = np.load(VD / "uid_map_from_src.npy")
    vo = Voice(VD)
    n, n_old = vo.n, len(b2c)
    new = np.setdiff1d(np.arange(n), b2c)
    print(f"{n} units, {n_old} kept, {len(new)} new: {new.tolist()}")
    ac_new = np.load(ACOUSTIC)
    ac_old = np.load(src / "acoustic.npy")
    d = np.nanmax(np.abs(np.nan_to_num(ac_new[b2c]) - np.nan_to_num(ac_old)))
    print(f"acoustic table: kept units differ from the source voice's rows by at most {d:.2e}")
    assert d < 1e-4

    # ---- edge vectors ----
    z = np.load(src_jc)
    E_old, S_old = z["end"].astype(np.float32), z["start"].astype(np.float32)
    st, du, _, _ = voicedb.units()
    st, du = st[:n].astype(np.int64), du[:n].astype(np.int64)
    x = np.memmap(paths.TOM8, np.float32, "r")
    ctx = lambda c: np.concatenate([frames_at(x, c + o, 160, NMEL) for o in OFFS], axis=1)  # noqa: E731
    fe, fs = ctx(st + du), ctx(st)
    mu, sd = fe[b2c].mean(0), fe[b2c].std(0) + 1e-6
    pit = np.stack([vo.f0_start, vo.f0_mid, vo.f0_end], 1).astype(np.float32)
    extra = np.c_[pit / 100.0, (pit > 0).astype(np.float32), np.log1p(du)[:, None] / 6.0].astype(np.float32)
    dev = "cuda"
    rng = np.random.default_rng(0)
    held = rng.random(n_old) < 0.05
    res = {}
    for tag, F, T in (("end", fe, E_old), ("start", fs, S_old)):
        X = torch.tensor(np.c_[(F - mu) / sd, extra], device=dev)
        Y = torch.tensor(T, device=dev)
        tr = torch.tensor(b2c[~held], device=dev)
        ytr = Y[torch.tensor(np.flatnonzero(~held), device=dev)]
        net = Edge(X.shape[1], T.shape[1]).to(dev)
        opt = torch.optim.AdamW(net.parameters(), lr=1e-3, weight_decay=1e-6)
        sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, 400)
        for ep in range(400):
            perm = torch.randperm(len(tr), device=dev)
            for a in range(0, len(perm), 4096):
                i = perm[a:a + 4096]
                loss = ((net(X[tr[i]]) - ytr[i]) ** 2).mean()
                opt.zero_grad()
                loss.backward()
                opt.step()
            sched.step()
        with torch.no_grad():
            P = net(X).cpu().numpy()
        ph, th = P[b2c[held]], T[held]
        r2 = 1 - ((ph - th) ** 2).sum() / ((th - th.mean(0)) ** 2).sum()
        # what matters downstream is distances between vectors: compare on random pairs of held units
        i, j = rng.integers(0, held.sum(), 20000), rng.integers(0, held.sum(), 20000)
        dt, dp = ((th[i] - th[j]) ** 2).sum(1), ((ph[i] - th[j]) ** 2).sum(1)
        print(f"{tag} vectors: fitted on {int((~held).sum())} kept units; on {int(held.sum())} held aside: explained {100 * r2:.1f}%, "
              f"pair distances (fitted vs stored against a stored one) correlate {np.corrcoef(dt, dp)[0, 1]:.3f}", flush=True)
        full = np.zeros((n, T.shape[1]), np.float32)
        full[b2c] = T
        full[new] = P[new]
        res[tag] = full
    out_jc.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out_jc, end=res["end"], start=res["start"], scal=z["scal"])

    # ---- unit_props ----
    P_old = np.load(src_props / "unit_props.npy")
    names = json.loads((src_props / "names.json").read_text())
    st12 = lambda v: np.where(v > 20, 12 * np.log2(np.maximum(v, 1.0) / 100.0), 0.0)  # noqa: E731
    voiced = ((vo.f0_start > 0) | (vo.f0_mid > 20)).astype(np.float64)
    props = np.c_[st12(vo.f0_end.astype(float)), st12(vo.f0_start.astype(float)), st12(vo.f0_mid.astype(float)), voiced,
                  np.log(np.maximum(vo.dur_like.astype(float), 1.0)), np.nan_to_num(ac_new.astype(np.float64))]
    kd = sum(nm.startswith("start edge") for nm in names)
    for tag, M_old in (("start", z["start"]), ("end", z["end"])):
        mean = M_old.mean(0)
        _, _, Vt = np.linalg.svd((M_old - mean)[::17], full_matrices=False)
        props = np.c_[props, (res[tag] - mean) @ Vt[:kd].T]
    if any(nm.startswith("label ") for nm in names):
        props = np.c_[props, np.stack([getattr(vo, k).astype(float) for k in SP], 1)]
    props = props.astype(np.float32)
    assert props.shape[1] == P_old.shape[1] == len(names), (props.shape, P_old.shape, len(names))
    dd = np.abs(props[b2c] - P_old).max(0)
    print("unit_props: the rule against the kept units' stored rows, largest difference per column group: "
          + ", ".join(f"{g} {dd[[i for i, nm in enumerate(names) if nm.startswith(g)]].max():.2e}" for g in ("pitch", "voiced", "length", "spectral", "start edge", "end edge", "label")
                      if any(nm.startswith(g) for nm in names)))
    full = np.zeros_like(props)
    full[b2c] = P_old
    full[new] = props[new]
    out_props.mkdir(parents=True, exist_ok=True)
    for f in src_props.iterdir():
        if f.name not in ("sd.npy", "unit_props.npy") and not (out_props / f.name).exists():
            os.symlink(f.resolve(), out_props / f.name)
    np.save(out_props / "unit_props.npy", full)
    print(f"wrote {out_jc} and {out_props}/unit_props.npy ({full.shape}); new units' first five values: ")
    for u in new:
        print(f"   {u}: " + " ".join(f"{v:7.2f}" for v in full[u, :5]))


if __name__ == "__main__":
    main()
