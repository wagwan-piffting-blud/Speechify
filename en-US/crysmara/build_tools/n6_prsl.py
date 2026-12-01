"""Donna-learned preselection (the donna_patch.py analog for a native voice). Renders the TRAIN Wayback clips (even
stems), reads every slot's triphone key from the UID dump, lines each Donna half-phone up with its slot, and rewrites
the VIN's prsl groups for the keys Donna was seen in:
  --mode only   the group becomes Donna's units for that key (most used first)
  --mode front  Donna's units first, then the stock group (adds the ones it lacked)
A unit is used only when its half-phone class equals the slot's. Keys with fewer than --min observations keep the
stock group. Selection still prices every candidate (joins, F0 edge, targets); only the pool changes.
--teacher TRACE.json (att_trace_texts.py): AT&T Mara's played units on the cue texts are observations too, weight 1
against --donna-weight W for Donna's (the Wayback clips in the trace are skipped unless --teacher-wayback).
--dur-guard G: a key whose Donna units' median duration exceeds G x the stock group's 75th percentile keeps the stock
units after Donna's (phrase-final lengthened units would otherwise be the only choice mid-phrase).
--env K=V (repeatable) sets an SPFY_* variable for the renders, e.g. an engine-revert switch to reproduce an older run.
  python n6_prsl.py VOICE_DIR MAP.json OUT_VOICE_DIR [--mode only|front] [--min N] [--set train|all] [--dur-guard G]
                    [--env K=V ...]"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import CANON, DONNA, ROWS, SYNTH, arg, donna_rows, norm  # noqa: E402
from n6_map import DUMP  # noqa: E402
from skin_bake import xor  # noqa: E402
from vin_transplant import riff_chunks  # noqa: E402
import difflib  # noqa: E402
import re  # noqa: E402


ENV = dict(e.split("=", 1) for i, e in enumerate(sys.argv) if i and sys.argv[i - 1] == "--env")


def render(vd, text):
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    base.update(ENV)
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.txt"
        tf.write_text(text, encoding="utf-8")
        dump = Path(td) / "d.ndjson"
        r = subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), str(vd), str(Path(td) / "o.wav")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env={**base, "SPFY_UID_DUMP": str(dump), "SPFY_FE_RAW_DUMP": "1"})
        ev = [json.loads(ln) for ln in dump.read_text().splitlines()] if dump.exists() else []
    raw = " ".join(ln for ln in r.stderr.splitlines() if ln.startswith("[fe-raw]"))
    words = [(w.lower(), re.findall(r"([a-z]+)\(p", body))
             for w, body in re.findall(r"<([^\s>]+) \([^)]*\)[^\[]*\[(.*?)\] >", raw)]
    ctx = {(e["phrase"], e["slot"]): e["ctx"] for e in ev if e["t"] == "cands"}
    picks = sorted((e for e in ev if e["t"] == "pick"), key=lambda e: (e["phrase"], e["slot"]))
    return words, [(p["uid"], ctx[(p["phrase"], p["slot"])]) for p in picks]


def observe(vd, stem, rows, lab, cmap):
    words, slots = render(vd, (DONNA / f"{stem}.txt").read_text(encoding="utf-8", errors="replace"))
    pairs = [(lab[u], c[1]) for u, c in slots if u >= 0]
    if not slots:
        return [], pairs
    pau = {slots[0][1][1] & ~1, slots[0][1][1] | 1}
    slots = [s for s in slots if s[1][1] not in pau]
    pos, k = [], 0
    for _, ph in words:
        pos.append(k)
        k += 2 * len(ph)
    if k != len(slots):
        return [], pairs
    dwords = defaultdict(list)
    for r in rows:
        dwords[(r["wi"], r["word"])].append(r)
    dkeys = sorted(dwords)
    sm = difflib.SequenceMatcher(None, [norm(w) for _, w in dkeys], [norm(w) for w, _ in words], autojunk=False)
    obs = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            continue
        for a, b in zip(range(i1, i2), range(j1, j2)):
            ph = words[b][1]
            for r in dwords[dkeys[a]]:
                if r["k"] >= len(ph) or CANON.get(ph[r["k"]], ph[r["k"]]) != CANON.get(r["phone"], r["phone"]):
                    continue
                want = cmap.get(str(r["unit"]))
                if want is None or want < 0:
                    continue
                obs.append((tuple(slots[pos[b] + 2 * r["k"] + r["half"] - 1][1]), want))
    return obs, pairs


def observe_teacher(vd, item, cmap):
    """(key, uid) for every half-phone where AT&T's played unit (teacher trace) lines up with the FE slot"""
    words, slots = render(vd, item["text"])
    if not slots:
        return []
    pau = {slots[0][1][1] & ~1, slots[0][1][1] | 1}
    slots = [s for s in slots if s[1][1] not in pau]
    pos, k = [], 0
    for _, ph in words:
        pos.append(k)
        k += 2 * len(ph)
    if k != len(slots):
        return []
    tw = item["words"]
    sm = difflib.SequenceMatcher(None, [norm(w) for w, _ in tw], [norm(w) for w, _ in words], autojunk=False)
    obs = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            continue
        for a, b in zip(range(i1, i2), range(j1, j2)):
            segs, ph = tw[a][1], words[b][1]
            for j, p in enumerate(ph):
                for half in (1, 2):
                    q = 2 * j + half - 1
                    if q >= len(segs) or segs[q][1] != half or \
                            CANON.get(segs[q][0], segs[q][0]) != CANON.get(p, p):
                        continue
                    uid = cmap.get(str(segs[q][2]))
                    if uid is not None and uid >= 0:
                        obs.append((tuple(slots[pos[b] + q][1]), uid))
    return obs


def main():
    vd, m, out = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), Path(sys.argv[3])
    cmap, lab = m["map"], m["n6_label"]
    mode, min_sup = arg("--mode", "only"), int(arg("--min", "1"))
    stems = sorted({r["stem"] for r in json.loads(ROWS.read_text())})
    keep = set(stems[0::2]) if arg("--set", "train") == "train" else set(stems)
    by = defaultdict(list)
    for r in donna_rows():
        if r["stem"] in keep:
            by[r["stem"]].append(r)
    with ThreadPoolExecutor(22) as ex:
        res = list(ex.map(lambda s: observe(vd, s, by[s], lab, cmap), sorted(by)))
    cls = defaultdict(Counter)
    for _, pairs in res:
        for lb, c in pairs:
            cls[lb][c] += 1
    code = {lb: c.most_common(1)[0][0] for lb, c in cls.items()}
    seen = defaultdict(Counter)
    n_obs = n_cls = 0
    wd = float(arg("--donna-weight", "1"))
    sources = [(wd, [o for obs, _ in res for o in obs])]
    if arg("--teacher"):
        items = json.loads(Path(arg("--teacher")).read_text(encoding="utf-8"))
        items = {k: v for k, v in items.items() if k.startswith("cue_") or "--teacher-wayback" in sys.argv}
        with ThreadPoolExecutor(22) as ex:
            tob = [o for obs in ex.map(lambda it: observe_teacher(vd, it, cmap), items.values()) for o in obs]
        print(f"teacher: {len(items)} texts, {len(tob)} AT&T half-phone observations", flush=True)
        sources.append((1.0, tob))
    for w, obs in sources:
        for key, uid in obs:
            n_obs += 1
            if code.get(lab[uid]) != key[1]:
                n_cls += 1
                continue
            seen[key[0] * 10000 + key[1] * 100 + key[2]][uid] += w

    buf = xor((vd / f"{vd.name}.vin").read_bytes())
    chunks = riff_chunks(buf)
    pr = dict((f.decode("latin-1"), p) for f, p in chunks)["prsl"]
    n_groups = struct.unpack_from("<I", pr, 0)[0]
    groups, p = {}, 4
    for _ in range(n_groups):
        n, key = struct.unpack_from("<II", pr, p)
        p += 8
        groups[key] = list(struct.unpack_from(f"<{n - 1}I", pr, p))
        p += 4 * (n - 1)
    guard = float(arg("--dur-guard", "0"))
    if guard:
        rows = subprocess.run([DUMP, "--index", str(vd / f"{vd.name}.vin")], capture_output=True, text=True,
                              check=True).stdout.splitlines()[1:]
        udur = [int(ln.split("\t")[3]) for ln in rows]
    changed = added = guarded = 0
    sizes = []
    for key, cnt in seen.items():
        if sum(cnt.values()) < min_sup:
            continue
        donna = [u for u, _ in cnt.most_common()]
        stock = groups.get(key, [])
        long_donna = False
        if guard and len(stock) >= 4:
            sd = sorted(udur[u] for u in stock)
            dd = sorted(udur[u] for u in donna)
            long_donna = dd[len(dd) // 2] > guard * sd[(3 * len(sd)) // 4]
        if long_donna:
            guarded += 1
            new = donna + [u for u in stock if u not in set(donna)]
        elif mode == "only":
            new = donna
        else:
            new = donna + [u for u in stock if u not in set(donna)]
        added += sum(1 for u in donna if u not in set(stock))
        if new != stock:
            changed += 1
        groups[key] = new
        sizes.append((len(stock), len(new)))
    body = bytearray(struct.pack("<I", len(groups)))
    for key in sorted(groups):
        g = groups[key]
        body += struct.pack("<II", len(g) + 1, key) + struct.pack(f"<{len(g)}I", *g)
    vin = bytearray(buf[8:12])
    for fcc, payload in chunks:
        if fcc == b"prsl":
            payload = bytes(body)
        vin += fcc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{vd.name}.vin").write_bytes(xor(b"RIFF" + struct.pack("<I", len(vin)) + bytes(vin)))
    for f in (f"{vd.name}16.vdb", f"{vd.name}8.vdb", f"{vd.name}.vcf"):
        if (vd / f).exists() and not (out / f).exists():
            os.link(vd / f, out / f)
    st = sum(a for a, _ in sizes) / max(len(sizes), 1)
    nw = sum(b for _, b in sizes) / max(len(sizes), 1)
    print(f"mode {mode} min {min_sup}: {n_obs} Donna observations ({n_cls} class-mismatched, dropped); "
          f"{len(seen)} keys seen, {changed} groups changed ({guarded} kept stock: Donna's units long), "
          f"{added} units added; "
          f"mean group size stock {st:.0f} -> {nw:.1f}; {len(groups)} groups -> {out}")


if __name__ == "__main__":
    main()
