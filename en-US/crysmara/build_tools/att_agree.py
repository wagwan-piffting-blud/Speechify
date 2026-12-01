"""Same-unit agreement of AT&T NV 5.1 Mara (shipped bundle, rulebook swaps applied) with 2.x Donna on the held-out
Wayback clips, in Crystal unit space: each label-checked donna_units.json row against the unit AT&T played at the
same word / phone / half (att_played on exe 0x47140 LEAVE). With --vs ROWS.json (n6_agree.py --out) it also scores
that voice on exactly the rows both scored. Writes OUT.json {stem: [[word, [[phone, half, unit], ...]], ...]}.
  python att_agree.py OUT.json [--set test|train|all] [--vs N6_ROWS.json] [--limit N] [--workers 12]"""
import difflib
import json
import re
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, r"/home/wags/Documents/ATTTomMara/lib")
sys.path.insert(0, r"/home/wags/Documents/ATTTomMara/tools")
sys.path.insert(0, r"/home/wags/Documents/ATTTomMara")
from n6_agree import CANON, DONNA, ROWS, arg, donna_rows, norm  # noqa: E402

BUNDLE = Path(r"/home/wags/Documents/ATTTomMara/voices/data51_mara_bundle")


def att_words(text):
    from att_played import played
    rows = played(text, BUNDLE, "mara16")
    words = []
    for r in rows:
        if r["seg"].startswith("pau"):
            continue
        if r["ws"] or not words:
            words.append([r["word"], []])
        m = re.match(r"([a-z]+)(\d)$", r["seg"])
        if m:
            words[-1][1].append([m.group(1), int(m.group(2)), r["pack"]])
    return words


def one(stem):
    try:
        return stem, att_words((DONNA / f"{stem}.txt").read_text(encoding="utf-8", errors="replace"))
    except Exception as e:
        return stem, str(e)


def main():
    out = Path(sys.argv[1])
    stems = sorted({r["stem"] for r in json.loads(ROWS.read_text())})
    which = arg("--set", "test")
    keep = set(stems[1::2]) if which == "test" else set(stems[0::2]) if which == "train" else set(stems)
    by = defaultdict(list)
    for r in donna_rows():
        if r["stem"] in keep:
            by[r["stem"]].append(r)
    todo = sorted(by)
    if arg("--limit"):
        todo = todo[:int(arg("--limit"))]
    traced = json.loads(out.read_text()) if out.exists() else {}
    need = [s for s in todo if s not in traced]
    with ProcessPoolExecutor(int(arg("--workers", "12"))) as ex:
        for k, (s, w) in enumerate(ex.map(one, need)):
            if isinstance(w, str):
                print(f"  {s}: {w}", flush=True)
                continue
            traced[s] = w
            if k % 20 == 0:
                print(f"  {k}/{len(need)} traced", flush=True)
    out.write_text(json.dumps(traced), encoding="utf-8")
    res = {}
    for s in todo:
        if s not in traced:
            continue
        aw = traced[s]
        dwords = defaultdict(list)
        for r in by[s]:
            dwords[(r["wi"], r["word"])].append(r)
        dkeys = sorted(dwords)
        sm = difflib.SequenceMatcher(None, [norm(w) for _, w in dkeys], [norm(w) for w, _ in aw], autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag != "equal":
                continue
            for a, b in zip(range(i1, i2), range(j1, j2)):
                segs = aw[b][1]
                for r in dwords[dkeys[a]]:
                    p = 2 * r["k"] + r["half"] - 1
                    if p >= len(segs) or CANON.get(segs[p][0], segs[p][0]) != CANON.get(r["phone"], r["phone"]) \
                            or segs[p][1] != r["half"]:
                        continue
                    res[(s, r["wi"], r["k"], r["half"])] = segs[p][2] == r["unit"]
    n_rows = sum(len(by[s]) for s in todo)
    print(f"AT&T Mara 5.1 set={which}: {len(traced)} clips traced; scored {len(res)}/{n_rows} Donna halves; "
          f"same unit {sum(res.values()) / max(len(res), 1):.1%}")
    if arg("--vs"):
        vs = {(r["stem"], r["wi"], r["k"], r["half"]): r["same"] for r in json.loads(Path(arg("--vs")).read_text())}
        both = sorted(set(res) & set(vs))
        print(f"on the {len(both)} halves both scored: AT&T {sum(res[k] for k in both) / max(len(both), 1):.1%}, "
              f"{Path(arg('--vs')).stem} {sum(vs[k] for k in both) / max(len(both), 1):.1%}")


if __name__ == "__main__":
    main()
