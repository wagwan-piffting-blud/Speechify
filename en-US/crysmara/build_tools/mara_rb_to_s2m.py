"""AT&T Mara rulebook (settled entries, Crystal.dat unit ids) -> s2m pins for a native Mara voice, through the
n6_map.py table. Context rules are rb_to_s2m.py's. A word is kept only when every unit maps to a same-label uid and
its unit count equals the voice FE's half-phone count for that word in the entry's phrase.
--fill: a unit with no uid at all is filled from a contiguous neighbour (p+1 when p and p+2 bracket it) or else with the
uid the voice itself plays for that half-phone in the entry's phrase; a word missing from the phrase text (7:30, PM, AM)
is found among the FE words (p -> pea, a -> ay, m -> the em/emm after them) and its neighbours come from the FE words.
--only-new BASE.s2m writes only rows whose (word, prev, next) key BASE does not have.
  python mara_rb_to_s2m.py VOICE_DIR MAP.json OUT.s2m [--strict] [--fill] [--only-new BASE.s2m]"""
import json
import sys
from pathlib import Path

sys.path.insert(0, r"/home/wags/Documents/ATTTomMara/tools/plan")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import render  # noqa: E402
from rb_to_s2m import ANY_WORDS, neighbours  # noqa: E402

OVERLAP_OK = "--strict" not in sys.argv
FILL = "--fill" in sys.argv
RB = Path(r"/home/wags/Documents/ATTTomMara/rulebook/mara_units.json")
ALIAS = {"p": ("pea",), "a": ("ay",), "m": ("em", "emm")}


def fe_find(words, name):
    """index of the FE word for rulebook word `name` (alias-aware), or None"""
    names = [w for w, _ in words]
    if name in names:
        return names.index(name)
    for al in ALIAS.get(name, ()):
        for k, w in enumerate(names):
            if w == al and (name != "m" or (k and names[k - 1] in ("pea", "ay"))):
                return k
    return None


def fill(uids, played):
    """(filled uids, number of half-phones taken from the voice's own picks)"""
    out, n_played = list(uids), 0
    for k, v in enumerate(out):
        if v is not None:
            continue
        p = out[k - 1] if k else None
        q = uids[k + 1] if k + 1 < len(uids) else None
        if p is not None and q is not None and q == p + 2:
            out[k] = p + 1
        elif played and k < len(played) and played[k] >= 0:
            out[k] = played[k]
            n_played += 1
    return out, n_played


def main():
    vd, m, out = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), Path(sys.argv[3])
    cmap = m["map"]
    d = json.loads(RB.read_text(encoding="utf-8"))
    ents = [e for e in next(v for v in d.values() if isinstance(v, list)) if e.get("status") == "settled"]
    ents.sort(key=lambda e: (e.get("settled_on") or "", e.get("id")))
    fe_cache = {}
    table, dropped, filled = {}, [], []
    for e in ents:
        u = (e.get("untouched") or "").lower()
        anyc = "any" in u and "ftab" not in u
        keep_prev = ">" in u
        ph = e.get("phrase", "")
        if ph not in fe_cache:
            fw, fu, fc = render(vd, ph, {"SPFY_2_MODE": "1"})
            pau = {fc[0] & ~1, fc[0] | 1} if fc else set()
            sp = [x for x, c in zip(fu, fc) if c not in pau]
            fe_cache[ph] = ({w: len(p) for w, p in fw}, fw, sp)
        for i, w in enumerate(x for x in e.get("words", []) if x.get("units")):
            name = w["word"].lower()
            uids = [cmap.get(str(x)) for x in w["units"]]
            counts, fwords, sp = fe_cache[ph]
            fi = fe_find(fwords, name) if FILL else None
            fe_name = fwords[fi][0] if fi is not None else name
            if FILL and any(v is None for v in uids):
                played = None
                if fi is not None and 2 * len(fwords[fi][1]) == len(uids):
                    k0 = sum(2 * len(p) for _, p in fwords[:fi])
                    played = sp[k0:k0 + len(uids)] if len(sp) == sum(2 * len(p) for _, p in fwords) else None
                uids, n_played = fill([None if v is None else (v if v >= 0 else -v - 1) for v in uids], played)
                if 3 * n_played > len(uids):
                    dropped.append((e["id"], name, f"{n_played} of {len(uids)} half-phones would be the voice's own "
                                                   f"picks (the user's units are not in the bank)"))
                    continue
                if n_played:
                    filled.append((e["id"], name, n_played, len(uids)))
            if OVERLAP_OK and not any(v is None for v in uids):
                uids = [v if v >= 0 else -v - 1 for v in uids]
            if any(v is None or v < 0 for v in uids):
                miss = sum(v is None for v in uids)
                ovl = sum(v is not None and v < 0 for v in uids)
                dropped.append((e["id"], name, f"unmapped: {miss} no-uid, {ovl} label-mismatch of {len(uids)}"))
                continue
            if 2 * counts.get(fe_name, -1) != len(uids):
                dropped.append((e["id"], name, f"count {len(uids)} vs FE {2 * counts.get(fe_name, -1)}"))
                continue
            nb = neighbours(ph, name)
            if nb is None and fi is not None:
                nb = (fwords[fi - 1][0] if fi else "^", fwords[fi + 1][0] if fi + 1 < len(fwords) else "$")
            name = fe_name
            if anyc or (e["id"], w["word"].lower()) in ANY_WORDS:
                pv, nx = "*", "*"
            elif nb is None:
                dropped.append((e["id"], name, "not in phrase"))
                continue
            else:
                pv, nx = nb
                if nx == "$" and i == 0 and "ftab" in u and not keep_prev:
                    pv = "*"
            if pv not in "*^$" and nx not in "*^$":
                table.setdefault((name, pv, "*"), (uids, e["id"], 0))
                table.setdefault((name, "*", nx), (uids, e["id"], 0))
            table[(name, pv, nx)] = (uids, e["id"], 1)
    lines = ["# s2m pins from ATTTomMara rulebook/mara_units.json via n6_map (mara_rb_to_s2m.py)"]
    have = set()
    for i, a in enumerate(sys.argv):
        if a == "--only-new":
            for ln in Path(sys.argv[i + 1]).read_text(encoding="utf-8").splitlines():
                b = ln.split("#")[0].split()
                if len(b) >= 4:
                    have.add(tuple(b[:3]))
    for (name, pv, nx), (uids, eid, _) in sorted(table.items()):
        if (name, pv, nx) in have:
            continue
        lines.append(f"{name} {pv} {nx} " + " ".join(map(str, uids)) + f"   # {eid}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(table)} rows from {len(ents)} entries; dropped {len(dropped)} words:")
    for x in dropped:
        print("  ", *x, flush=True)
    for eid, name, n, t in filled:
        print(f"   filled from the voice's own picks: {eid} {name} {n} of {t} half-phones")


if __name__ == "__main__":
    main()
