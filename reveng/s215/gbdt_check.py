"""spfy's tree walker (spfy_gbdt_eval) against LightGBM itself, on rows built to sit ON the models' own split
thresholds: each value is one of that feature's thresholds, the float32 just below or above it, 0, a NaN, or a
random float32. Reports, per model, how many scores are bit-for-bit equal and the largest difference.
  python gbdt_check.py OUT_DIR MODEL.txt [MODEL.txt ...] [--rows 200000]"""
import subprocess
import sys
from pathlib import Path

import lightgbm as lgb
import numpy as np

from gbdt_pack import pack, tree_blocks
from tom_choice import arg

EVAL = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_gbdt_eval"


def rows_for(text, n_feat, n, rng):
    th = [[] for _ in range(n_feat)]
    cats = {}
    for kv in tree_blocks(text):
        if "split_feature" not in kv:
            continue
        cb = [int(x) for x in kv.get("cat_boundaries", "").split()]
        for f, t, d in zip(kv["split_feature"].split(), kv["threshold"].split(), kv["decision_type"].split()):
            if int(d) & 1:
                k = int(float(t))
                cats[int(f)] = max(cats.get(int(f), 0), 32 * (cb[k + 1] - cb[k]))
            else:
                th[int(f)].append(float(t))
    X = rng.standard_normal((n, n_feat)).astype(np.float32).astype(np.float64) * 50
    for f, top in cats.items():
        # category features: whole numbers around the sets' range, halves, small negatives, NaN
        v = rng.integers(-3, top + 40, n).astype(np.float64)
        kind = rng.integers(0, 10, n)
        v[kind == 0] += 0.5
        v[kind == 1] = -0.5
        v[kind == 2] = np.nan
        v[kind == 3] = 3e9
        X[:, f] = v
    for f in range(n_feat):
        if not th[f] or f in cats:
            continue
        t = np.array(th[f])
        pick = t[rng.integers(0, len(t), n)]
        f32 = pick.astype(np.float32)
        kind = rng.integers(0, 8, n)
        col = X[:, f]
        col[kind == 0] = pick[kind == 0]
        col[kind == 1] = f32[kind == 1]
        col[kind == 2] = np.nextafter(f32, np.float32(-np.inf))[kind == 2]
        col[kind == 3] = np.nextafter(f32, np.float32(np.inf))[kind == 3]
        col[kind == 4] = 0.0
        col[kind == 5] = np.nan
    return X


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    n = int(arg("--rows", "200000"))
    rng = np.random.default_rng(1)
    models = [Path(a) for a in sys.argv[2:] if a.endswith(".txt")]
    worst = 0.0
    for mp in models:
        text = mp.read_text()
        b = lgb.Booster(model_str=text)
        nf = b.num_feature()
        sg = out / f"{mp.parent.name}_{mp.stem}.sgbt"
        sg.write_bytes(pack(text))
        X = rows_for(text, nf, n, rng)
        X.astype("<f8").tofile(out / "rows.f64")
        line = [f"{mp.parent.name}/{mp.name}: {b.num_trees()} trees, {nf} features, {sg.stat().st_size / 1e6:.2f} MB packed ({mp.stat().st_size / 1e6:.2f} MB text)"]
        for flag, raw in (("--raw", True), ("", False)):
            cmd = [EVAL, str(sg), str(out / "rows.f64"), str(out / "out.f64")] + ([flag] if flag else [])
            subprocess.run(cmd, check=True, capture_output=True)
            mine = np.fromfile(out / "out.f64", "<f8")
            ref = b.predict(X, raw_score=raw)
            d = np.abs(mine - ref)
            worst = max(worst, float(d.max()))
            line.append(f"{'raw sum' if raw else 'final score'}: bit-equal on {int((mine == ref).sum())} of {n}, largest difference {d.max():.3g}")
        print("   ".join(line))
    (out / "rows.f64").unlink()
    (out / "out.f64").unlink()
    print(f"largest difference over all models: {worst:.3g}")


if __name__ == "__main__":
    main()
