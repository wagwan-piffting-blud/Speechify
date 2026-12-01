"""Pin the halfphone index convention used by prsl group keys.

This is the blocker for everything downstream. prsl keys encode
(left_hp, center_hp, right_hp); to generate or widen a group we must know
what function of a unit's (phone_center, is_first_half) yields center_hp.
A first guess -- phone_center*2 + (is_first?0:1) -- matched only 1941/4000
sampled units, so it is wrong or only half right.

Method: for every group, every candidate unit in it MUST satisfy
    f(phone_center[u], is_first_half[u]) == center_hp(group)
for the true f. So score each candidate mapping by the fraction of
(group, unit) pairs it satisfies. The true one should score ~1.000; anything
else falls apart on a corpus this size.

    python prsl_convention.py
"""
from collections import Counter
from pathlib import Path

import numpy as np

VIN = Path(r"/home/wags/Documents/Speechify/en-US/tom/tom.vin")
XOR, STRIDE = 0xCE, 29
PC_OFF, HALF_OFF, CTX_OFF = 0x14, 0x15, 0x17


def chunks(buf, start, end):
    out = {}
    i = start
    while i + 8 <= end:
        cid = buf[i:i + 4].tobytes()
        sz = int.from_bytes(buf[i + 4:i + 8].tobytes(), "little")
        out[cid] = (i + 8, sz)
        i += 8 + sz + (sz & 1)
    return out


raw = np.fromfile(str(VIN), dtype=np.uint8) ^ XOR
top = chunks(raw, 12, len(raw))
for cid, (o, sz) in list(top.items()):
    if cid == b"LIST":
        top.update(chunks(raw, o + 4, o + sz))

uo, usz = top[b"unit"]
do, dsz = chunks(raw, uo, uo + usz)[b"data"]
n_units = dsz // STRIDE
blk = raw[do:do + n_units * STRIDE].reshape(n_units, STRIDE)
pc = blk[:, PC_OFF].astype(np.int64)
fh = blk[:, HALF_OFF].astype(np.int64)
ctx = blk[:, CTX_OFF:CTX_OFF + 4].astype(np.int64)

print(f"{n_units} units")
print(f"phone_center range {pc.min()}..{pc.max()}, "
      f"distinct {len(np.unique(pc))}")
print(f"is_first_half values {sorted(Counter(fh.tolist()))[:6]}")
print(f"phone_ctx cols: "
      f"{[f'{ctx[:,i].min()}..{ctx[:,i].max()}' for i in range(4)]}")

po, psz = top[b"prsl"]
group_count = int.from_bytes(raw[po:po + 4].tobytes(), "little")
p = po + 4
groups = []
for _ in range(group_count):
    n = int.from_bytes(raw[p:p + 4].tobytes(), "little")
    key = int.from_bytes(raw[p + 4:p + 8].tobytes(), "little")
    nc = max(0, n - 1)
    groups.append((key, np.frombuffer(raw[p + 8:p + 8 + 4 * nc].tobytes(),
                                      dtype="<u4").astype(np.int64)))
    p += 8 + 4 * nc

# Flatten to (center_hp, uid) pairs.
cent, uids = [], []
for key, cands in groups:
    c = (key // 100) % 100
    ok = cands[cands < n_units]
    cent.append(np.full(len(ok), c, dtype=np.int64))
    uids.append(ok)
cent = np.concatenate(cent)
uids = np.concatenate(uids)
print(f"\n{len(uids)} (group, unit) pairs to explain")

CANDS = {
    "pc*2 + fh":            pc[uids] * 2 + fh[uids],
    "pc*2 + (1-fh)":        pc[uids] * 2 + (1 - fh[uids]),
    "pc*2":                 pc[uids] * 2,
    "pc*2 + 1":             pc[uids] * 2 + 1,
    "pc":                   pc[uids],
    "(pc-1)*2 + fh":        (pc[uids] - 1) * 2 + fh[uids],
    "(pc-1)*2 + (1-fh)":    (pc[uids] - 1) * 2 + (1 - fh[uids]),
}
print(f"\n{'mapping':22s} {'exact match':>12s}")
print("-" * 36)
best = None
for name, v in CANDS.items():
    acc = float((v == cent).mean())
    print(f"{name:22s} {acc:11.4f}")
    if best is None or acc > best[1]:
        best = (name, acc)
print(f"\nbest: {best[0]} at {best[1]:.4f}")

if best[1] < 0.99:
    print("\nNo simple mapping explains it. Look at what the residual does:")
    v = CANDS[best[0]]
    bad = np.nonzero(v != cent)[0][:200000]
    if len(bad):
        delta = (cent[bad] - v[bad])
        print("  most common (expected - predicted) offsets:")
        for d, k in Counter(delta.tolist()).most_common(8):
            print(f"     {d:+4d}  x{k}")
        # Is the residual explained by is_first_half being wrong, or by the
        # unit appearing in a NEIGHBOUR's group (context backoff)?
        print(f"  of the mismatches, "
              f"{100.0*float((np.abs(delta) == 1).mean()):.1f}% are off by "
              f"exactly 1 (i.e. the OTHER half of the same phone)")
