"""Labels for a set of clips from the run labeller, rules as measured on 2026-11-26:
  CONFIRMED   a run the selector predicted whose forced score is CONF_Z (3.0) or more spreads above other takes of
              the same sounds (run_label2.py rows, src "selector" / "both"); overlapping ones thinned to the best set
  CORRECTED   an alternative chain of the selector's candidates (src "list") that beats the selector's own units over
              the same half-phones head to head by MARGIN (3.0) or more per unit, join bonus removed (run_ab.py rows);
              its first and last unit are dropped; it overrides what the selector said there
-> OUT_DIR/<stem>.json {"n_slots", "labels": {slot: unit}, "kind": {slot: "confirmed" | "corrected"}}
--key DENSE_DIR: against the plain decode's confident units (clean clips only).
  python labels_final.py LABEL2_DIR AB.json PICKS.json OUT_DIR [--conf-z 3] [--margin 3] [--key DENSE_DIR]"""
import json
import sys
from pathlib import Path

from run_label_score import choose, load


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    rows, ab = load(sys.argv[1], None), json.loads(Path(sys.argv[2]).read_text())
    picks = json.loads(Path(sys.argv[3]).read_text())
    out = Path(sys.argv[4])
    out.mkdir(parents=True, exist_ok=True)
    cz, mg = float(arg("--conf-z", 3.0)), float(arg("--margin", 3.0))
    kd = arg("--key", "")
    by = {}
    for r in ab:
        if (r["alt"] - r["sel"] - (r["joins_alt"] - r["joins_sel"])) / r["n"] >= mg:
            by.setdefault(r["stem"], []).append(r)
    n_all = n_conf = n_corr = 0
    k = {"confirmed": [0, 0], "corrected": [0, 0], "corrected, differs from the selector": [0, 0]}
    for stem, rs in rows.items():
        lab, kind = {}, {}
        for r in choose([dict(r, z=r["z"] - cz) for r in rs if r["src"] != "list"], 0.0):
            for j in range(r["n"]):
                lab[r["slot0"] + j], kind[r["slot0"] + j] = r["unit0"] + j, "confirmed"
        for r in choose([dict(r, z=(r["alt"] - r["sel"]) / r["n"]) for r in by.get(stem, [])], 0.0):
            for j in range(1, r["n"] - 1):
                lab[r["slot0"] + j], kind[r["slot0"] + j] = r["unit0"] + j, "corrected"
        (out / f"{stem}.json").write_text(json.dumps({"n_slots": len(picks[stem]), "labels": {str(s): u for s, u in sorted(lab.items())},
                                                      "kind": {str(s): v for s, v in sorted(kind.items())}}))
        n_all += len(picks[stem])
        n_conf += sum(v == "confirmed" for v in kind.values())
        n_corr += sum(v == "corrected" for v in kind.values())
        if kd and (Path(kd) / f"{stem}.json").exists():
            gold = {2 * q["p"] + q["h"]: q["unit"] for q in json.loads((Path(kd) / f"{stem}.json").read_text())["positions"] if q["conf"] >= 1.0}
            for s, u in lab.items():
                if s in gold:
                    k[kind[s]][0] += 1
                    k[kind[s]][1] += gold[s] == u
                    if kind[s] == "corrected" and picks[stem][str(s)][0] != u:
                        k["corrected, differs from the selector"][0] += 1
                        k["corrected, differs from the selector"][1] += gold[s] == u
    print(f"{len(rows)} clips, {n_all} half-phones: confirmed {n_conf} ({100 * n_conf / max(n_all, 1):.1f}%), corrected {n_corr} ({100 * n_corr / max(n_all, 1):.2f}%) -> {out}")
    if kd:
        for name, (a, b) in k.items():
            print(f"   key: {name}: {a} checked, right {100 * b / max(a, 1):.2f}%")


if __name__ == "__main__":
    main()
