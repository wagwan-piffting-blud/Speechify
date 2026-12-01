"""Labels for training from the run labeller PLUS the gap decoder:
   confirmed   the confirmed selector runs (the gap decoder's anchors)
   gap         gap_decode.py picks whose margin over the runner-up is at least --margin (default 2.0): these include
               short runs, joins and half-phones where the selector's first choice was wrong
-> OUT_DIR/<stem>.json in labels_final.py's layout ({"n_slots", "labels", "kind"}), read by labels_dense.py.
--key DENSE_DIR prints how often each kind is right (clean clips).
  python labels_gap.py GAP_DIR OUT_DIR [--margin 2.0] [--key DENSE_DIR]"""
import json
import sys
from pathlib import Path


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    gap_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    mg = float(arg("--margin", 2.0))
    kd = arg("--key", "")
    n_all = n_conf = n_gap = n_dif = 0
    k = {"confirmed": [0, 0], "gap": [0, 0], "gap, differs from the selector": [0, 0]}
    for p in sorted(gap_dir.glob("*.json")):
        d = json.loads(p.read_text())
        lab, kind, dif = {}, {}, set()
        for s0, u0, n in d["anchors"]:
            for j in range(n):
                lab[s0 + j], kind[s0 + j] = u0 + j, "confirmed"
        for s, v in d["gap"].items():
            if v[1] >= mg and int(s) not in lab:
                lab[int(s)], kind[int(s)] = v[0], "gap"
                if v[0] != v[2]:
                    dif.add(int(s))
        (out / p.name).write_text(json.dumps({"n_slots": d["n_slots"], "labels": {str(s): u for s, u in sorted(lab.items())},
                                              "kind": {str(s): v for s, v in sorted(kind.items())}}))
        n_all += d["n_slots"]
        n_conf += sum(v == "confirmed" for v in kind.values())
        n_gap += sum(v == "gap" for v in kind.values())
        n_dif += len(dif)
        if kd and (Path(kd) / p.name).exists():
            gold = {2 * q["p"] + q["h"]: q["unit"] for q in json.loads((Path(kd) / p.name).read_text())["positions"] if q["conf"] >= 1.0}
            for s, u in lab.items():
                if s in gold:
                    k[kind[s]][0] += 1
                    k[kind[s]][1] += gold[s] == u
                    if s in dif:
                        k["gap, differs from the selector"][0] += 1
                        k["gap, differs from the selector"][1] += gold[s] == u
    print(f"{n_all} half-phones: confirmed runs {n_conf} ({100 * n_conf / max(n_all, 1):.1f}%), gap labels at margin >= {mg:g}: {n_gap} ({100 * n_gap / max(n_all, 1):.1f}%), "
          f"of which {n_dif} differ from the selector's first choice -> {out}")
    if kd:
        for name, (a, b) in k.items():
            print(f"   key: {name}: {a} checked, right {100 * b / max(a, 1):.2f}%")


if __name__ == "__main__":
    main()
