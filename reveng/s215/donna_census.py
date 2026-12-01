"""Why Speechify 3.0.5 does not play the unit 2.x Donna played, and what Donna's choices say about 2.x's search.

Gold: donna_units.json (Donna's Wayback clips traced into Crystal 1.4 units; one row per identified half-phone).
Base: a native Crystal voice rendered by spfy (byte-identical to 3.0.5), aligned to the gold rows exactly as
n6_agree.py does (words by text, the FE's phone count must match). Per held-out row where the base plays a different
unit, the miss is filed under the first place Donna's unit drops out of 3.0.5's search:
  inventory     Donna's Crystal unit has no uid in this voice
  anchor        the slot was covered by a word/syllable anchor run that did not contain Donna's unit
  not_offered   preselection never put Donna's unit in the slot's candidate list
  pruned        offered, but cut by the target-cost early exit (sentinel cost)
  lost_target   scored, but its target cost is above the winner's (the component that loses most is recorded)
  lost_path     its target cost is at or below the winner's, so joins / the path decided
Weight-free signatures of the two searches, over consecutive slots where Donna's units are both identified:
contiguity (unit u then u+1, i.e. playing straight through a recording) split by mid-phone / phone boundary /
word boundary, and token reuse (how often the most common unit for a word position is the one played).
  python donna_census.py VOICE_DIR MAP.json OUT_DIR [--set test|train|all] [--env K=V ...] [--limit N]
     [--crs-times] [--text-rules FILE]"""
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, "/home/wags/Documents/Speechify/en-US/crysmara/build_tools")
import n6_agree as NA  # noqa: E402

COMPS = ("sp", "flag", "ccos", "d", "f0")
SENTINEL = 9999.0
# DONNA_ROWS swaps the gold file; the train/test split always comes from the shipped gold's stems.
# S215_SPLIT_ROWS / S215_TEXT_DIR / S215_MAP retarget the tools to another voice's gold (tom_env.sh).
SPLIT_ROWS = Path(os.environ.get("S215_SPLIT_ROWS", NA.ROWS))
if os.environ.get("DONNA_ROWS"):
    NA.ROWS = Path(os.environ["DONNA_ROWS"])
if os.environ.get("S215_TEXT_DIR"):
    NA.DONNA = Path(os.environ["S215_TEXT_DIR"])
PV_MAP = Path(os.environ.get("S215_MAP", "/home/wags/ctmp/crysmara_rebuild_list/n6c_map.json"))
_PV = {}


def gold_rows(r):
    """A gold row counts when it has a unit, or pool-verification candidates ("pv", gold_pv.py)."""
    return r["unit"] >= 0 or bool(r.get("pv"))


def pv_resolve(r, cands):
    """Row with no top-run unit: the first pv candidate (Crystal uid) whose CrysMara unit is in the slot's pool."""
    if r["unit"] >= 0 or not r.get("pv"):
        return r
    if "map" not in _PV:
        _PV["map"] = json.loads(PV_MAP.read_text())["map"]
    for c in r["pv"]:
        m = _PV["map"].get(str(c))
        if m is not None and m >= 0 and m in cands:
            return dict(r, unit=c, pv_used=True)
    return None


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def arm_voice(arm):
    """The voice directory inside an arm (ARM/voice/<name>)."""
    return next(p for p in sorted((Path(arm) / "voice").iterdir()) if p.is_dir())


def stem_env(env, stem):
    """Env values may name per-clip files: "{stem}" is replaced by the clip's stem."""
    return {k: v.replace("{stem}", stem) for k, v in env.items()}


class Word(tuple):
    """(word, phones) from the FE dump; .syl = phone indices (> 0) where a new syllable starts; .tone = the FE's
    phrase accent / boundary tone on the word ("L-L%", "L-H%", ...; "" for none)."""
    syl = ()
    tone = ""


def syl_starts(words):
    """Non-pause slot indices of syllable-initial first halves that are not word-initial."""
    out, k = set(), 0
    for wd in words:
        out |= {k + 2 * s for s in getattr(wd, "syl", ())}
        k += 2 * len(wd[1])
    return out


def voice_args(vd):
    """A folder named after its voice goes to the engine as it is; one that is not (NAME.vin in a folder of another
    name) as its three files."""
    p = Path(vd)
    vins = sorted(p.glob("*.vin")) if p.is_dir() else []
    if len(vins) == 1 and vins[0].stem != p.name:
        n = vins[0].stem
        return [str(vins[0]), str(p / f"{n}8.vdb"), str(p / f"{n}.vcf")]
    return [str(vd)]


def render(vd, text, env, keep_pau=False):
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.txt"
        tf.write_text(text, encoding="utf-8")
        dump = Path(td) / "d.ndjson"
        r = subprocess.run([NA.SYNTH, "-s", "--no-update-check", "-f", str(tf), *voice_args(vd), str(Path(td) / "o.wav")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env={**base, **env, "SPFY_UID_DUMP": str(dump), "SPFY_FE_RAW_DUMP": "1",
                                "SPFY_HP_COMP_DUMP": "1"})
        ev = [json.loads(ln) for ln in dump.read_text().splitlines()] if dump.exists() else []
    picks = sorted((e for e in ev if e["t"] == "pick"), key=lambda p: (p["phrase"], p["slot"]))
    cands = {(e["phrase"], e["slot"]): e for e in ev if e["t"] == "cands"}
    emits = {(e["phrase"], e["slot"]): e["uid"] for e in ev if e["t"] == "emit"}
    comps, phrase, last_hp, cur = defaultdict(dict), -1, None, None
    for ln in r.stderr.splitlines():
        if ln.startswith('{"hp_comp_slot"'):
            h = json.loads(ln)
            if last_hp is None or h["hp"] <= last_hp:
                phrase += 1
            last_hp = h["hp"]
            cur = (phrase, h["hp"])
        elif ln.startswith('{"hp_comp"') and cur is not None:
            c = json.loads(ln)
            comps[cur][c["uid"]] = c
    raw = " ".join(ln for ln in r.stderr.splitlines() if ln.startswith("[fe-raw]"))
    words = []
    for w, body in re.findall(r"<([^\s>]+) \([^)]*\)[^\[]*\[(.*?)\] >", raw):
        ph, syl = [], []
        for tok in re.findall(r"\.\d|[a-z]+(?=\(p)", body):
            if tok[0] == ".":
                syl.append(len(ph))
            else:
                ph.append(tok)
        wd = Word((WORD_ALIAS.get(w.lower(), w.lower()), ph))
        wd.syl = tuple(s for s in syl if 0 < s < len(ph))
        tm = re.search(r";(\S+)", body)
        wd.tone = tm.group(1) if tm else ""
        words.append(wd)
    slots = []
    if picks:
        c0 = cands.get((picks[0]["phrase"], picks[0]["slot"]), {}).get("phone", -1)
        pau = {c0 & ~1, c0 | 1}
        for p in picks:
            key = (p["phrase"], p["slot"])
            cd = cands.get(key, {})
            is_pau = cd.get("phone", -1) in pau
            if is_pau and not keep_pau:
                continue
            slots.append({"pick": p["uid"], "played": p["uid"] if p["uid"] >= 0 else emits.get(key, -1),
                          "anchor": p["uid"] < 0, "cands": set(cd.get("uids", [])), "comps": comps.get(key, {}),
                          "phrase": p["phrase"], "pslot": p["slot"], "pau": is_pau, "cls": cd.get("phone", -1)})
    return words, slots


def classify(want, s):
    if s["anchor"]:
        return "anchor", None
    if want not in s["cands"]:
        return "not_offered", None
    cw, cg = s["comps"].get(want), s["comps"].get(s["pick"])
    if cw is None or cw["total"] >= SENTINEL:
        return "pruned", None
    if cg is None:
        return "lost_path", None
    if cw["total"] > cg["total"]:
        delta = {k: cw[k] - cg[k] for k in COMPS}
        return "lost_target", max(delta, key=delta.get)
    return "lost_path", None


def align(rows, words, slots):
    """Gold rows -> {slot: (row, word)}, plus the set of word-initial slots; (None, None) if the FE's phone count
    does not match the rendered slots."""
    pos, k = [], 0
    for _, ph in words:
        pos.append(k)
        k += 2 * len(ph)
    if k != len(slots):
        return None, None
    dwords = defaultdict(list)
    for r in rows:
        dwords[(r["wi"], r["word"])].append(r)
    dkeys = sorted(dwords)
    sm = NA.difflib.SequenceMatcher(None, [NA.norm(w) for _, w in dkeys], [NA.norm(w) for w, _ in words],
                                    autojunk=False)
    gold = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            continue
        for a, b in zip(range(i1, i2), range(j1, j2)):
            ph = words[b][1]
            for r in dwords[dkeys[a]]:
                if r["k"] >= len(ph) or NA.CANON.get(ph[r["k"]], ph[r["k"]]) != NA.CANON.get(r["phone"], r["phone"]):
                    continue
                slot = pos[b] + 2 * r["k"] + r["half"] - 1
                if slot < len(slots):
                    rr = pv_resolve(r, slots[slot].get("cands", set()))
                    if rr is not None:
                        gold[slot] = (rr, words[b][0])
    return gold, set(pos)


def text_rules(text, rules):
    """--text-rules FILE: "after WORD" / "before WORD" lines add a comma after / before that word (case-insensitive,
    whole word) unless punctuation is already there. Commas change the FE's phrasing only, not its words."""
    for kind, w in rules:
        if kind == "after":
            text = re.sub(rf"\b({re.escape(w)})\b(?![,.;:!?])", r"\1,", text, flags=re.I)
        else:
            text = re.sub(rf"(?<![,.;:!?])(\s+)({re.escape(w)})\b", r",\1\2", text, flags=re.I)
    return text


UNITS = r"(?:FEET|FT|FOOT|MILES?|MI|NM|MB|INCHES|INCH|IN|DEGREES|PERCENT|KNOTS?|KT|MPH|METERS?|YARDS?)"
# Pronunciation layer for tests: S215_TEXT_SUB="regex=>replacement;;..." rewrites the text (inside crs_times), and
# S215_WORD_ALIAS="fe_word=gold_word,..." maps the FE's word back so the gold still aligns.
TEXT_SUB = [tuple(x.split("=>", 1)) for x in os.environ.get("S215_TEXT_SUB", "").split(";;") if "=>" in x]
WORD_ALIAS = dict(x.split("=", 1) for x in os.environ.get("S215_WORD_ALIAS", "").split(",") if "=" in x)


def crs_times(text):
    """What CRS handed Speechify for clock times (Donna's audio, Parakeet: "at 5.01", "at 11.20"): a 3-4 digit
    number, or "H MM", after at/until/by/before/after (not after highs/lows/temperature) with minutes 00-59 and no
    unit following, becomes H:MM; the FE then reads "five o wun" where the bare "501" gave "five hundred wun"."""
    for pat, rep in TEXT_SUB:
        text = re.sub(pat, rep, text)
    lead = r"(?<!HIGHS )(?<!LOWS )(?<!TEMPERATURE )(?<!TEMPERATURES )\b(AT|UNTIL|BY|BEFORE|AFTER)\s+"
    text = re.sub(lead + rf"(\d{{1,2}})([0-5]\d)\b(?!\s*{UNITS}\b)", r"\1 \2:\3", text, flags=re.I)
    return re.sub(lead + rf"(\d{{1,2}})\s([0-5]\d)\b(?!\s*{UNITS}\b)", r"\1 \2:\3", text, flags=re.I)


CRS_TIMES = "--crs-times" in sys.argv
TEXT_RULES = []
if "--text-rules" in sys.argv:
    TEXT_RULES = [tuple(ln.split(None, 1)) for ln in
                  Path(sys.argv[sys.argv.index("--text-rules") + 1]).read_text().splitlines() if ln.strip()]


def score_stem(vd, stem, rows, cmap, env):
    text = (NA.DONNA / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")
    if CRS_TIMES:
        text = crs_times(text)
    if TEXT_RULES:
        text = text_rules(text, TEXT_RULES)
    words, slots = render(vd, text, stem_env(env, stem))
    gold, word_start = align(rows, words, slots)
    if gold is None:
        return {"stem": stem, "skipped": True}
    misses, n_same, n_pv, same_pv = [], 0, 0, 0
    for slot, (r, w) in gold.items():
        want = cmap.get(str(r["unit"]))
        got = slots[slot]["played"]
        n_pv += bool(r.get("pv_used"))
        same_pv += bool(r.get("pv_used")) and got == want
        if want is None or want < 0:
            misses.append({"cat": "inventory", "comp": None, "word": w})
            continue
        if got == want:
            n_same += 1
            continue
        cat, comp = classify(want, slots[slot])
        misses.append({"cat": cat, "comp": comp, "word": w, "phone": r["phone"], "half": r["half"]})
    trans = []
    sylset = syl_starts(words)
    for slot in sorted(gold):
        if slot + 1 not in gold:
            continue
        kind = "mid" if slot % 2 == 0 else ("word" if slot + 1 in word_start else
                                            ("syl" if slot + 1 in sylset else "phone"))
        u1, u2 = gold[slot][0]["unit"], gold[slot + 1][0]["unit"]
        b1, b2 = slots[slot]["played"], slots[slot + 1]["played"]
        trans.append({"kind": kind, "gold_contig": u2 == u1 + 1, "base_contig": b1 >= 0 and b2 == b1 + 1,
                      "gold_far": abs(u2 - u1 - 1) > 2, "base_far": b1 < 0 or abs(b2 - b1 - 1) > 2})
    tokens = [(f"{w}|{r['k']}|{r['half']}", r["unit"], cmap.get(str(r["unit"])), slots[slot]["played"])
              for slot, (r, w) in gold.items()]
    return {"stem": stem, "n": len(gold), "same": n_same, "misses": misses, "trans": trans, "tokens": tokens,
            "n_pv": n_pv, "same_pv": same_pv}


_W = {}


def _init(vd, map_path, env):
    _W.update(vd=vd, env=env, cmap=json.loads(Path(map_path).read_text(encoding="utf-8"))["map"])


def _score_one(job):
    stem, rows = job
    return score_stem(_W["vd"], stem, rows, _W["cmap"], _W["env"])


def main():
    vd, out = Path(sys.argv[1]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    env = dict(e.split("=", 1) for i, e in enumerate(sys.argv) if i and sys.argv[i - 1] == "--env")
    stems = sorted({r["stem"] for r in json.loads(SPLIT_ROWS.read_text())})
    which = arg("--set", "test")
    keep = set(stems[1::2]) if which == "test" else set(stems[0::2]) if which == "train" else set(stems)
    by = defaultdict(list)
    for r in json.loads(NA.ROWS.read_text()):
        if r["stem"] in keep and gold_rows(r):
            by[r["stem"]].append(r)
    todo = sorted(by)[:int(arg("--limit", "100000"))]
    with ProcessPoolExecutor(22, initializer=_init, initargs=(vd, sys.argv[2], env)) as ex:
        res = list(ex.map(_score_one, [(s, by[s]) for s in todo]))
    (out / "census.json").write_text(json.dumps(res), encoding="utf-8")
    ok = [r for r in res if not r.get("skipped")]
    n = sum(r["n"] for r in ok)
    same = sum(r["same"] for r in ok)
    misses = [m for r in ok for m in r["misses"]]
    lines = [f"{vd.parent.name}/{vd.name} set={which} {' '.join(f'{k}={v}' for k, v in env.items())}",
             f"stems {len(ok)} of {len(res)} aligned; gold half-phones {n}; base plays Donna's unit {same} "
             f"({same / max(n, 1):.1%})"]
    n_pv = sum(r.get("n_pv", 0) for r in ok)
    if n_pv:
        s_pv = sum(r.get("same_pv", 0) for r in ok)
        lines.append(f"  of which pool-verified (low-vote) gold {n_pv}: plays Donna's {s_pv / n_pv:.1%}; "
                     f"top-run gold {n - n_pv}: {(same - s_pv) / max(n - n_pv, 1):.1%}")
    lines += ["", "Where Donna's unit drops out (share of misses):"]
    cats = Counter(m["cat"] for m in misses)
    for c in ("inventory", "anchor", "not_offered", "pruned", "lost_target", "lost_path"):
        lines.append(f"  {c:12} {cats[c]:6}  {cats[c] / max(len(misses), 1):6.1%}")
    comp = Counter(m["comp"] for m in misses if m["cat"] == "lost_target")
    lines.append("  lost_target, component that loses most: " + ", ".join(f"{k} {v}" for k, v in comp.most_common()))
    lines += ["", "Playing straight through a recording (unit u then u+1), same slot pairs:"]
    trans = [t for r in ok for t in r["trans"]]
    for kind in ("mid", "phone", "syl", "word"):
        ts = [t for t in trans if t["kind"] == kind]
        g = sum(t["gold_contig"] for t in ts)
        b = sum(t["base_contig"] for t in ts)
        gf = sum(t.get("gold_far", False) for t in ts)
        bf = sum(t.get("base_far", False) for t in ts)
        lines.append(f"  {kind:6} pairs {len(ts):6}   2.x {g / max(len(ts), 1):6.1%}   3.0.5 {b / max(len(ts), 1):6.1%}"
                     f"   far switch (skip > 2): 2.x {gf / max(len(ts), 1):6.2%}  3.0.5 {bf / max(len(ts), 1):6.2%}")
    occ = defaultdict(list)
    for r in ok:
        for key, gu, _, played in r["tokens"]:
            occ[key].append((gu, played))
    gtop = btop = tot = 0
    for key, v in occ.items():
        if len(v) < 3:
            continue
        gtop += Counter(g for g, _ in v).most_common(1)[0][1]
        btop += Counter(p for _, p in v).most_common(1)[0][1]
        tot += len(v)
    lines += ["", f"Token reuse over word positions seen 3+ times ({tot} occurrences): most common unit's share "
                  f"2.x {gtop / max(tot, 1):.1%}, 3.0.5 {btop / max(tot, 1):.1%}"]
    (out / "census.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
