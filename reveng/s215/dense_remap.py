"""Clip labels moved to a voice built by tom_piece_build.py: every unit goes through uid_map_from_src.npy, and the
new recording's units are written in where the clip speaks its words.
  python dense_remap.py VOICE_DIR SRC_DENSE FE_DIR OUT_DENSE [--fill] [--conf 4.5]
     --fill: for each piece in VOICE_DIR/build.json, a clip gets the piece's units where its front-end file has the
             same words with the same sounds as the clip the piece was cut from (the word before the piece, the
             words it covers): the piece's units on its slots, the unit played before it and the unit the voice
             resumes at on the two slots either side. In the piece's own clip that is where it was cut from.
  -> OUT_DENSE/<clip>.json (real files, also for clips without a front-end file), counts printed"""
import json
import re
import sys
from pathlib import Path

import numpy as np

from tom_choice import arg


def fe_words(path):
    """[(word, [sounds], first phone index)]"""
    out, p0 = [], 0
    for tok in re.findall(r"<[^>]*>", path.read_text(encoding="utf-8", errors="replace")):
        ph = re.findall(r"([a-z]+)\(p", tok)
        out.append((re.sub(r"[^a-z0-9']", "", tok[1:].split()[0].lower()), ph, p0))
        p0 += len(ph)
    return out


def main():
    vd, src, fe, out = (Path(x) for x in sys.argv[1:5])
    fill, conf = "--fill" in sys.argv, float(arg("--conf", 4.5))
    m = np.load(vd / "uid_map_from_src.npy")
    pieces = json.loads((vd / "build.json").read_text()).get("pieces", []) if fill else []
    pats = []
    for pc in pieces:
        ws = fe_words(fe / f"{pc['ref_stem']}.fe") if (fe / f"{pc['ref_stem']}.fe").exists() else fe_words(Path(arg("--ref-fe", "")) / f"{pc['ref_stem']}.fe")
        s0, s1 = pc["slots"][0] - 1, pc["slots"][-1] + 1  # the slot played before the piece, the slot the voice resumes at
        k0 = next(i for i, (_, ph, q0) in enumerate(ws) if 2 * q0 <= s0 < 2 * (q0 + len(ph)))
        k1 = next(i for i, (_, ph, q0) in enumerate(ws) if 2 * q0 <= s1 < 2 * (q0 + len(ph)))
        base = 2 * ws[k0][2]
        units = {s0 - base: pc["after_unit"], s1 - base: pc["resume_unit"], **{s - base: u for s, u in zip(pc["slots"], pc.get("fill_units", pc["new_uids"]))}}
        pats.append(([(w, ph) for w, ph, _ in ws[k0:k1 + 1]], units, pc["name"]))
        print(f"piece {pc['name']}: words {' '.join(w for w, _, _ in ws[k0:k1 + 1])}; {len(units)} half-phones")
    out.mkdir(parents=True, exist_ok=True)
    n = moved = filled = clips = 0
    for f in sorted(src.glob("*.json")):
        d = json.loads(f.read_text())
        for q in d["positions"]:
            if q["unit"] >= 0:
                n += 1
                moved += int(m[q["unit"]]) != q["unit"]
                q["unit"] = int(m[q["unit"]])
        ff = fe / f"{f.stem}.fe"
        if pats and ff.exists():
            ws = fe_words(ff)
            pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
            hit = False
            for seq, units, _ in pats:
                for i in range(len(ws) - len(seq) + 1):
                    if [(w, ph) for w, ph, _ in ws[i:i + len(seq)]] == seq:
                        base = 2 * ws[i][2]
                        for rel, u in units.items():
                            q = pos.get(base + rel)
                            if q is not None:
                                q["unit"], q["conf"] = int(u), max(float(q.get("conf", 0.0)), conf)
                                q["restored"] = True
                                filled += 1
                                hit = True
            clips += hit
        (out / f.name).write_text(json.dumps(d))
    print(f"{src} -> {out}: {n} labels, {moved} renumbered; {filled} half-phones in {clips} clips given the new recording's units")


if __name__ == "__main__":
    main()
