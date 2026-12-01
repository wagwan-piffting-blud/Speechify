"""Are two voices' neighbour-context cost tables (VIN `ccos`) the same thing?  Cells are matched by LABEL NAME
(the label order differs per voice), per half-phone class (label, side) and slot (pp2, pp1, pn1, pn2); triangle order
is i = 1..n-1, j = 0..i-1. Reports the correlation of matched cells overall, per slot, and per centre phone.
  python ccos_cmp.py A.vin B.vin"""
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402


def load(vin):
    r = V.Riff(V.read_encoded(Path(vin)))
    blob = r.get(b"ccos")
    body = {t: b for t, b, _ in V.split_chunks(blob, 0, len(blob))}
    lb = body[b"labl"]
    n = struct.unpack_from("<I", lb, 0)[0]
    p, names = 4, []
    for _ in range(n):
        ln = struct.unpack_from("<H", lb, p)[0]
        names.append(lb[p + 2:p + 2 + ln].decode("latin-1"))
        p += 2 + ln
    tri = n * (n - 1) // 2
    d = body[b"data"]
    rec = 8 + 4 * tri
    assert len(d) == 2 * n * 4 * rec, (len(d), n, rec)
    full = np.zeros((2 * n, 4, n, n), np.float32)
    ii, jj = zip(*[(i, j) for i in range(1, n) for j in range(i)])
    ii, jj = np.array(ii), np.array(jj)
    for c in range(2 * n):
        for s in range(4):
            t = np.frombuffer(d, "<f4", tri, (c * 4 + s) * rec + 8)
            full[c, s, ii, jj] = t
            full[c, s, jj, ii] = t
    return names, full


def main():
    (na, a), (nb, b) = load(sys.argv[1]), load(sys.argv[2])
    common = [x for x in na if x in nb]
    ia, ib = [na.index(x) for x in common], [nb.index(x) for x in common]
    print(f"A {len(na)} labels, B {len(nb)} labels, common {len(common)}; only A {sorted(set(na) - set(nb))}, "
          f"only B {sorted(set(nb) - set(na))}")
    print("label order identical for the common prefix:", na[:len(common)] == nb[:len(common)])
    n = len(common)
    iu = np.triu_indices(n, 1)
    xs, ys, per_slot, per_phone = [], [], [[], [], [], []], {}
    for side in (0, 1):
        for k, name in enumerate(common):
            ca, cb = side * len(na) + ia[k], side * len(nb) + ib[k]
            for s in range(4):
                x = a[ca, s][np.ix_(ia, ia)][iu]
                y = b[cb, s][np.ix_(ib, ib)][iu]
                xs.append(x)
                ys.append(y)
                per_slot[s].append((x, y))
                per_phone.setdefault(name, []).append((x, y))
    x, y = np.concatenate(xs), np.concatenate(ys)
    print(f"matched cells {len(x)}: A mean {x.mean():.4f} sd {x.std():.4f}; B mean {y.mean():.4f} sd {y.std():.4f}; "
          f"zeros A {np.mean(x == 0):.1%} B {np.mean(y == 0):.1%}; identical cells {np.mean(x == y):.1%}")
    print(f"Pearson r {np.corrcoef(x, y)[0, 1]:.3f}")
    for s, lab in enumerate(("pp2", "pp1", "pn1", "pn2")):
        u = np.concatenate([p for p, _ in per_slot[s]])
        v = np.concatenate([q for _, q in per_slot[s]])
        print(f"   slot {lab}: r {np.corrcoef(u, v)[0, 1]:.3f}")
    rs = sorted((float(np.corrcoef(np.concatenate([p for p, _ in v]), np.concatenate([q for _, q in v]))[0, 1]), k)
                for k, v in per_phone.items())
    print("   per centre phone r: lowest " + ", ".join(f"{k} {r:.2f}" for r, k in rs[:6]) + "; highest "
          + ", ".join(f"{k} {r:.2f}" for r, k in rs[-6:]) + f"; median {np.median([r for r, _ in rs]):.2f}")
    m0 = a.reshape(len(na) * 2, 4, -1)
    print(f"within A: tables of the two sides of one phone correlate "
          f"{np.mean([np.corrcoef(a[k, 1].ravel(), a[len(na) + k, 2].ravel())[0, 1] for k in range(len(na))]):.2f}; "
          f"distinct values A {len(np.unique(m0))}")


if __name__ == "__main__":
    main()
