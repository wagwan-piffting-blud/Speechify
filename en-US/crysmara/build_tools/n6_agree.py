"""Same-unit agreement of a native Mara voice with 2.x Donna on Wayback clips: each donna_units.json row (Crystal
unit Donna played at word wi, phone k, half) is mapped to a uid with n6_map.py's table; the voice renders the
clip text and the uid it picked at the same word/phone/half is compared. Words are aligned by text; a word counts
only when its FE phone count equals Donna's (max k + 1) and the picked unit's label equals Donna's phone.
  python n6_agree.py VOICE_DIR MAP.json [--set test|train|all] [--env K=V ...] [--out ROWS.json] [--limit N]"""
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import att_env  # noqa: E402,F401

SYNTH = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
DONNA = Path(r"/mnt/d/__crs/wayback_by_speaker/donna")
ROWS = Path(r"/home/wags/Documents/ATTTomMara/work/results/donna_units.json")
CANON = {"nx": "n", "ax": "ah", "ix": "ih", "dx": "t", "el": "l", "en": "n"}
JOINS = {}
VERBOSE = "--verbose" in sys.argv


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def render(vd, text, env):
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.txt"
        tf.write_text(text, encoding="utf-8")
        dump = Path(td) / "d.ndjson"
        r = subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), str(vd), str(Path(td) / "o.wav")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env={**base, **env, "SPFY_UID_DUMP": str(dump), "SPFY_FE_RAW_DUMP": "1"})
        ev = [json.loads(ln) for ln in dump.read_text().splitlines()] if dump.exists() else []
    picks = sorted((e for e in ev if e["t"] == "pick"), key=lambda p: (p["phrase"], p["slot"]))
    centre = {(e["phrase"], e["slot"]): e["phone"] for e in ev if e["t"] == "cands"}
    raw = " ".join(ln for ln in r.stderr.splitlines() if ln.startswith("[fe-raw]"))
    words = [(w.lower(), re.findall(r"([a-z]+)\(p", body))
             for w, body in re.findall(r"<([^\s>]+) \([^)]*\)[^\[]*\[(.*?)\] >", raw)]
    return words, [p["uid"] for p in picks], [centre.get((p["phrase"], p["slot"]), -1) for p in picks]


def speech_slots(uids, centres):
    """uids of the non-pause slots, in order; -1 = a slot an anchor's unit run covers (the engine emits nothing
    there). Pause slots are told apart by the slot's class (a phrase's first slot is always the pause class), not by
    the picked unit, which is -1 on covered slots."""
    if not centres:
        return []
    pau = {centres[0] & ~1, centres[0] | 1}
    return [u for u, c in zip(uids, centres) if c not in pau]


def donna_rows():
    """donna_units.json rows whose Crystal unit carries the half-phone label Donna's trace claims"""
    sys.path.insert(0, r"/home/wags/Documents/ATTTomMara/lib")
    from att_dat import Dat
    d = Dat()
    return [r for r in json.loads(ROWS.read_text())
            if r["unit"] >= 0 and d.halfphone(r["unit"]) == f"{r['phone']}{r['half']}"]


def norm(w):
    return re.sub(r"[^a-z0-9']", "", w.lower())


def score_stem(vd, stem, rows, lab, cmap, env):
    text = (DONNA / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")
    words, uids, centres = render(vd, text, env)
    units = speech_slots(uids, centres)
    uids = [u for u in uids if u >= 0]
    pos, k = [], 0
    for w, ph in words:
        pos.append(k)
        k += 2 * len(ph)
    JOINS[stem] = (sum(1 for a, b in zip(uids, uids[1:]) if b != a + 1), len(uids) - 1)
    if k != len(units):
        if VERBOSE:
            print(f"  {stem}: FE halves {k} != picked {len(units)}, skipped", flush=True)
        return []
    dwords = defaultdict(list)
    for r in rows:
        dwords[(r["wi"], r["word"])].append(r)
    dkeys = sorted(dwords)
    sm = difflib.SequenceMatcher(None, [norm(w) for _, w in dkeys], [norm(w) for w, _ in words], autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            continue
        for a, b in zip(range(i1, i2), range(j1, j2)):
            rs = dwords[dkeys[a]]
            ph = words[b][1]
            for r in rs:
                if r["k"] >= len(ph) or CANON.get(ph[r["k"]], ph[r["k"]]) != CANON.get(r["phone"], r["phone"]):
                    continue
                slot = pos[b] + 2 * r["k"] + r["half"] - 1
                if slot >= len(units):
                    continue
                got = units[slot]
                want = cmap.get(str(r["unit"]))
                if want is None or want < 0:
                    continue
                out.append({"stem": stem, "wi": r["wi"], "word": r["word"], "k": r["k"], "half": r["half"],
                            "phone": r["phone"], "ctx5": r["ctx5"], "donna": r["unit"], "want": want, "got": got,
                            "same": got == want, "near": abs(got - want) <= 2})
    return out


def main():
    vd, m = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    cmap, lab = m["map"], m["n6_label"]
    env = dict(e.split("=", 1) for i, e in enumerate(sys.argv) if i and sys.argv[i - 1] == "--env")
    stems = sorted({r["stem"] for r in json.loads(ROWS.read_text())})
    rows = donna_rows()
    which = arg("--set", "test")
    keep = set(stems[1::2]) if which == "test" else set(stems[0::2]) if which == "train" else set(stems)
    by = defaultdict(list)
    for r in rows:
        if r["stem"] in keep and r["unit"] >= 0:
            by[r["stem"]].append(r)
    todo = sorted(by)
    if arg("--limit"):
        todo = todo[:int(arg("--limit"))]
    res = []
    with ThreadPoolExecutor(22) as ex:
        for k, rr in enumerate(ex.map(lambda s: score_stem(vd, s, by[s], lab, cmap, env), todo)):
            res += rr
    n = len(res)
    same = sum(r["same"] for r in res)
    near = sum(r["near"] for r in res)
    n_rows = sum(len(by[s]) for s in todo)
    nj = sum(a for a, _ in JOINS.values())
    npairs = sum(b for _, b in JOINS.values())
    tag = " ".join(f"{k}={Path(v).name if os.sep in v or '/' in v else v}" for k, v in env.items())
    print(f"{vd.parent.name}/{vd.name} {tag} set={which} stems {len(todo)}: scored {n}/{n_rows}; "
          f"same-uid {same / max(n, 1):.1%}; joins {nj / max(npairs, 1):.1%} of unit pairs")
    if arg("--out"):
        Path(arg("--out")).write_text(json.dumps(res), encoding="utf-8")


if __name__ == "__main__":
    main()
