"""The user's ear-settled pins as ADDITIONAL training examples (user, 2026-11-29: "so long as you use the pins as
additional training, and not instead of the regular pipeline"), and a held-back fifth of them as a test. Each
rulebook entry's phrase becomes a text-only clip: the front end's output for the phrase, and unit labels on the
pinned words only (everything else unlabelled), in the voice's own unit numbering.
  python pins_to_clips.py tom|donna OUT_DIR [--test-mod 5]
     tom:   en-US/tom/tom.s2m rows (retail numbering -> restored through uid_map.npy), phrases from
            ATTTomMara/rulebook/tom_units.json by the entry id in each row's comment
     donna: en-US/crysmara/crysmara.s2m rows (CrysMara numbering), phrases from rulebook/mara_units.json
  -> OUT_DIR/txt/<id>.txt, fe/<id>.fe, dense/<id>.json (training entries), test_dense/<id>.json (held back: entry
     ids whose checksum % test-mod is 0), report.txt
A row is used when its word is found in the phrase with the row's neighbours and its unit count is the front end's
half-phone count for that word. Labels that are not of the slot's sound (or a sound it may trade with) are left to
the trainers, which drop them."""
import json
import re
import subprocess
import sys
import zlib
from collections import Counter
from pathlib import Path

import numpy as np

REPO = Path("/home/wags/Documents/Speechify")
RB = Path("/home/wags/Documents/ATTTomMara/rulebook")
VOICE = {"tom": (REPO / "en-US/tom/tom.s2m", RB / "tom_units.json", Path("/home/wags/ctmp/s2lab/restore_b/voice/all/uid_map.npy")),
         "donna": (REPO / "en-US/crysmara/crysmara.s2m", RB / "mara_units.json", None)}
PY = "/home/wags/.venvs/speechify/bin/python"


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def clean(w):
    return re.sub(r"[^a-z0-9']", "", w.lower())


def main():
    who, out = sys.argv[1], Path(sys.argv[2])
    s2m, rb, umap = VOICE[who]
    mod = int(arg("--test-mod", 5))
    um = np.load(umap) if umap else None
    phrases = {e["id"]: e["phrase"] for e in json.loads(rb.read_text(encoding="utf-8"))["entries"] if e.get("phrase") and e.get("id")}
    rows = {}
    n_rows = no_id = 0
    for ln in s2m.read_text(encoding="utf-8").splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        body, _, com = ln.partition("#")
        tok = body.split()
        if len(tok) < 4:
            continue
        n_rows += 1
        ids = [x for x in re.findall(r"[A-Za-z0-9_\-]+", com) if x in phrases]
        if not ids:
            no_id += 1
            continue
        units = [int(x) for x in tok[3:]]
        if um is not None:
            units = [int(um[u]) for u in units]
        rows.setdefault(ids[0], []).append((tok[0], tok[1], tok[2], units))
    for d in ("txt", "fe", "dense", "test_dense"):
        (out / d).mkdir(parents=True, exist_ok=True)
    for i in rows:
        (out / "txt" / f"{i}.txt").write_text(re.sub(r"\bfohr\b", "for", phrases[i], flags=re.I) + "\n")
    lst = out / "txt.list"
    lst.write_text("".join(f"{out / 'txt' / (i + '.txt')}\n" for i in rows))
    subprocess.run(["xargs", "-a", str(lst), PY, str(REPO / "s2lab/tools/swi_fe_dump.py"), str(out / "fe"), "--jobs", "8"], capture_output=True)
    stat = Counter()
    for i, rr in rows.items():
        ff = out / "fe" / f"{i}.fe"
        if not ff.exists():
            stat["no front-end output"] += 1
            continue
        t = ff.read_text(encoding="utf-8", errors="replace")
        toks = list(re.finditer(r"<[^>]*>", t))
        ws, p0, chunk = [], 0, 0
        for k, m in enumerate(toks):
            if k and "pau(" in t[toks[k - 1].end():m.start()]:
                chunk += 1
            ph = re.findall(r"([a-z]+)\(p", m[0])
            ws.append((clean(m[0][1:].split()[0]), ph, p0, chunk))
            p0 += len(ph)
        lab = {}
        for word, prev, nxt, units in rr:
            hit = False
            for k, (w, ph, q0, ch) in enumerate(ws):
                if w != clean(word) or 2 * len(ph) != len(units):
                    continue
                fp = "^" if k == 0 or ws[k - 1][3] != ch else ws[k - 1][0]
                fn = "$" if k + 1 == len(ws) or ws[k + 1][3] != ch else ws[k + 1][0]
                if prev not in ("*", fp) and clean(prev) != fp or nxt not in ("*", fn) and clean(nxt) != fn:
                    continue
                for j, u in enumerate(units):
                    lab[2 * q0 + j] = u
                hit = True
            stat["rows placed in their phrase" if hit else "rows not found in their phrase (word, neighbours or length differ)"] += 1
        if not lab:
            continue
        pos = [{"p": s // 2, "h": s % 2, "unit": int(lab.get(s, -1)), "conf": 4.5 if s in lab else 0.0, "chunk": int(ws_chunk)}
               for (w, ph, q0, ws_chunk) in ws for s in range(2 * q0, 2 * (q0 + len(ph)))]
        test = zlib.crc32(i.encode()) % mod == 0
        (out / ("test_dense" if test else "dense") / f"{i}.json").write_text(json.dumps({"stem": i, "n_phones": p0, "positions": pos}))
        stat["entries held back as the test" if test else "entries for training"] += 1
        stat["labelled half-phones, test" if test else "labelled half-phones, training"] += len(lab)
    rep = [f"{who}: {n_rows} pin rows, {no_id} without a rulebook phrase (not used), {len(rows)} entries with rows"] + [f"   {k}: {v}" for k, v in sorted(stat.items())]
    (out / "report.txt").write_text("\n".join(rep) + "\n")
    print("\n".join(rep))


if __name__ == "__main__":
    main()
