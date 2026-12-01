"""Runtime neighbour-context tables for spfy's SPFY_FIT_CCOS override: float32 [hp_class][slot][label][label] in the
TARGET voice's label order, hp_class = side * n_labels + label, values as the engine builds them from the VIN
((raw + 0.1) x slot scale off the diagonal, 0 on it).
  dump SRC.vin ORDER.vin OUT.f32     SRC's table re-ordered by label NAME into ORDER.vin's label order
                                     (labels SRC lacks keep ORDER.vin's own cells)"""
import sys

import numpy as np

from ccos_cmp import load

SCALE = np.array([[0.2, 1.0, 0.5, 0.1], [0.1, 0.5, 1.0, 0.2]], np.float32)


def runtime(raw):
    """raw [2n][4][n][n] (symmetric, 0 diagonal) -> runtime tables of the same shape."""
    n = raw.shape[2]
    out = (raw + np.float32(0.1)) * np.repeat(SCALE, n, axis=0)[:, :, None, None]
    out[:, :, np.arange(n), np.arange(n)] = 0.0
    return out.astype(np.float32)


def reorder(src_names, src, dst_names, dst):
    """src tables into dst's label order; cells with a label src lacks stay dst's."""
    ns, nd = len(src_names), len(dst_names)
    idx = [src_names.index(x) if x in src_names else -1 for x in dst_names]
    out = dst.copy()
    ok = [k for k in range(nd) if idx[k] >= 0]
    si = [idx[k] for k in ok]
    for side in (0, 1):
        for k in ok:
            out[side * nd + k][np.ix_(range(4), ok, ok)] = src[side * ns + idx[k]][np.ix_(range(4), si, si)]
    return out


def main():
    sn, sraw = load(sys.argv[2])
    dn, draw = load(sys.argv[3])
    out = reorder(sn, runtime(sraw), dn, runtime(draw))
    out.tofile(sys.argv[4])
    print(f"{sys.argv[4]}: {out.shape} float32, {len(dn)} labels; {sum(x in sn for x in dn)} labels taken from the source")


if __name__ == "__main__":
    main()
