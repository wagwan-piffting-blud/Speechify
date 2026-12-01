"""LightGBM text model -> the packed form spfy reads (spfy/src/usel/gbdt.h, "SGBT" version 2).
Refuses anything the engine's walker does not implement: a numeric split with a missing-value rule other than
"NaN counts as 0", more than one tree per round.
  python gbdt_pack.py MODEL.txt OUT.sgbt        (or import pack(text) -> bytes)"""
import struct
import sys
from pathlib import Path

import numpy as np


def tree_blocks(text):
    """the key=value lines of each tree, in file order"""
    body = text.split("end of trees")[0]
    return [dict(line.split("=", 1) for line in b.split("\n") if "=" in line) for b in body.split("\nTree=")[1:]]


def pack(text):
    head = text.partition("\nTree=")[0]
    hd = dict(line.split("=", 1) for line in head.split("\n") if "=" in line)
    if int(hd.get("num_tree_per_iteration", 1)) != 1 or int(hd.get("num_class", 1)) != 1:
        raise ValueError("more than one tree per round")
    obj = hd.get("objective", "regression").split()
    transform, sigmoid = 0, 1.0
    if obj[0] == "binary":
        transform = 1
        sigmoid = float(next((x.split(":")[1] for x in obj if x.startswith("sigmoid:")), 1.0))
    elif obj[0] not in ("regression", "lambdarank", "rank_xendcg", "regression_l1", "huber"):
        raise ValueError(f"objective {obj[0]} not supported")
    n_feat = int(hd["max_feature_idx"]) + 1
    trees, leaves, words = [], [], []
    feat, left, right, kind, thr, sets = [], [], [], [], [], []
    for kv in tree_blocks(text):
        nl = int(kv["num_leaves"])
        lv = [float(x) for x in kv["leaf_value"].split()]
        assert len(lv) == nl
        trees.append((len(feat), nl - 1, len(leaves)))
        leaves += lv
        if nl == 1:
            continue
        sf = [int(x) for x in kv["split_feature"].split()]
        th = [float(x) for x in kv["threshold"].split()]
        dt = [int(x) for x in kv["decision_type"].split()]
        lc = [int(x) for x in kv["left_child"].split()]
        rc = [int(x) for x in kv["right_child"].split()]
        assert len(sf) == len(th) == len(lc) == len(rc) == len(dt) == nl - 1 and nl - 1 <= 32767
        cb = [int(x) for x in kv.get("cat_boundaries", "").split()]
        ct = [int(x) for x in kv.get("cat_threshold", "").split()]
        for i in range(nl - 1):
            feat.append(sf[i])
            left.append(lc[i])
            right.append(rc[i])
            if dt[i] & 1:
                k = int(th[i])
                kind.append(1)
                thr.append(0.0)
                sets.append((len(words) + cb[k], cb[k + 1] - cb[k]))
            else:
                if dt[i] != 2:
                    raise ValueError(f"numeric split with decision type {dt[i]}: only 2 (NaN as 0) is supported")
                kind.append(0)
                thr.append(th[i])
                sets.append((0, 0))
        words += ct
    n_nodes = len(feat)
    out = bytearray(b"SGBT" + struct.pack("<IIII", 2, len(trees), n_feat, transform) + struct.pack("<d", sigmoid)
                    + struct.pack("<III", n_nodes, len(leaves), len(words)))
    out += np.array(trees, "<u4").reshape(-1, 3).tobytes()
    rec = np.zeros(n_nodes, dtype=[("f", "<u2"), ("l", "<i2"), ("r", "<i2"), ("k", "<u2"), ("t", "<f8")])
    rec["f"], rec["l"], rec["r"], rec["k"], rec["t"] = feat, left, right, kind, thr
    raw = bytearray(rec.tobytes())
    pair = np.array(sets, "<u4").reshape(-1, 2)
    view = np.frombuffer(raw, np.uint8).reshape(n_nodes, 16)
    cat = np.array(kind, bool)
    view[cat, 8:16] = np.frombuffer(pair[cat].tobytes(), np.uint8).reshape(-1, 8)
    out += raw + np.array(leaves, "<f8").tobytes() + np.array(words, "<u4").tobytes()
    return bytes(out)


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    b = pack(src.read_text())
    dst.write_bytes(b)
    n_trees, n_feat = struct.unpack_from("<II", b, 8)
    print(f"{dst}: {n_trees} trees, {n_feat} features, {len(b) / 1e6:.2f} MB (text was {src.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
