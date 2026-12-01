"""Where do 2.1.5 Donna's NOT-OFFERED units come from? Over a path_fit lattice pickle (every slot's 3.0.5 pool + Donna's
unit), classify each slot whose Donna unit is missing from the pool:
  class     does the unit's half-phone class match the slot's (pool members' class)?
  run       is it a continuation of Donna's previous unit (u-1 at slot-1) and/or does Donna continue from it (u+1 at
            slot+1)? and was the neighbouring Donna unit itself offered?
  extend    would "successor of an offered unit in the previous slot's pool" (or predecessor of one in the next slot's
            pool) have supplied it?
  python offer_probe.py DATA.pkl VOICE_DIR"""
import pickle
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from rank_fit import Voice

DUMP = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_dump_voice"


def phone_names(vd):
    vin = next(Path(vd).glob("*.vin"))
    out = subprocess.run([DUMP, "--phones", str(vin)], capture_output=True, text=True).stdout
    names = {}
    for ln in out.splitlines()[1:]:
        p = ln.split()
        if len(p) >= 2 and p[0].isdigit():
            names[int(p[0])] = p[1]
    return names


def unit_phone_names(vd):
    """Phone numbering of the UNIT TABLE (phone_center, phone_ctx bytes): the voice's label order. phone_names() is the
    feature order used by candidate-list keys; the two differ on d / dh / dx / er / en."""
    from ccos_cmp import load
    labels, _ = load(next(Path(vd).glob("*.vin")))
    return {i: nm for i, nm in enumerate(labels) if nm}


def main():
    data = pickle.loads(Path(sys.argv[1]).read_bytes())
    vo = Voice(sys.argv[2])
    names = phone_names(sys.argv[2])
    cls = vo.phone_center * 2 + (1 - vo.is_first_half)
    lab = lambda k: f"{names.get(int(k) // 2, '?')}{1 + int(k) % 2}"  # noqa: E731
    subs = Counter()
    c = Counter()
    n_gold = n_off = exact = tol = 0
    for st in data["stems"]:
        sl = st["slots"]
        for i, s in enumerate(sl):
            w = s["want"]
            if w < 0 or s["pau"] or len(s["uids"]) == 0:
                continue
            n_gold += 1
            pc = Counter(cls[s["uids"]].tolist()).most_common(1)[0][0]
            p = s["played"]
            exact += p == w
            near = [u for u in (w - 2, w - 1, w + 1, w + 2) if 0 <= u < vo.n and cls[u] == pc
                    and vo.file_idx[u] == vo.file_idx[w]]
            tol += p == w or (cls[w] != pc and p in near)
            pool = set(s["uids"].tolist())
            if w in pool:
                n_off += 1
                continue
            c["not_offered"] += 1
            c["class_match" if cls[w] == pc else "class_differs"] += 1
            if cls[w] != pc:
                subs[(lab(pc), lab(cls[w]))] += 1
                c["  class_differs, a right-class unit within 2 in Donna's recording" if near
                  else "  class_differs, none nearby"] += 1
                if near:
                    c["  ... and that unit IS in the pool" if any(u in pool for u in near)
                      else "  ... and that unit is NOT in the pool"] += 1
                continue
            prev = sl[i - 1] if i > 0 and sl[i - 1]["phrase"] == s["phrase"] else None
            nxt = sl[i + 1] if i + 1 < len(sl) and sl[i + 1]["phrase"] == s["phrase"] else None
            from_prev = prev is not None and prev["want"] >= 0 and w == prev["want"] + 1
            into_next = nxt is not None and nxt["want"] >= 0 and nxt["want"] == w + 1
            c[f"run: from_prev={int(from_prev)} into_next={int(into_next)}"] += 1
            if from_prev:
                c["  prev Donna unit offered" if prev["want"] in set(prev["uids"].tolist())
                  else "  prev Donna unit NOT offered"] += 1
            ext_f = prev is not None and (w - 1) in set(prev["uids"].tolist()) and vo.flag_b[w] != 0
            ext_b = nxt is not None and (w + 1) in set(nxt["uids"].tolist()) and vo.flag_b[w + 1] != 0
            c[f"extend: successor-of-prev-pool={int(ext_f)} predecessor-of-next-pool={int(ext_b)}"] += 1
            same_file_pool = (vo.file_idx[s["uids"]] == vo.file_idx[w]).any()
            c["pool has another unit of the same recording" if same_file_pool else "pool lacks the recording"] += 1
    print(f"Donna slots (non-pause, with a pool): {n_gold}; offered {n_off / n_gold:.1%}; "
          f"not offered {c['not_offered']} ({c['not_offered'] / n_gold:.1%})")
    print(f"this lattice's own picks: exact {exact / n_gold:.1%}; off-by-one tolerant (a wrong-class gold unit "
          f"counts as hit when the pick is a right-class unit within 2 of it, same recording) {tol / n_gold:.1%}")
    print("run / extend / recording counts below are over the class-MATCHING not-offered slots only")
    for k, v in sorted(c.items()):
        if k != "not_offered":
            print(f"  {k:60} {v:6}  {v / max(c['not_offered'], 1):6.1%}")
    print("class substitutions (3.0.5 slot asks for -> Donna's unit is), top 30:")
    for (a, b), v in subs.most_common(30):
        print(f"  {a:>5} -> {b:<5} {v:5}")


if __name__ == "__main__":
    main()
