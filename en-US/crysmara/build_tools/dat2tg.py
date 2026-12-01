"""TextGrids from Crystal's own AT&T half-phone labels (Crystal.dat), for spfy_vb_build's TextGrid path, which
reads only the "phones" tier: consecutive halves of one phone become one interval (time order, L then R), labels
go to stressed ARPAbet the way MFA writes them (ax -> AH0 so the builder's schwa give-back still fires, other
vowels stress 1), pau/brth -> silence "", nx -> N, q (glottal stop) folds into the following phone. The "words"
tier is copied from an existing MFA TextGrid of the same stem when there is one.
  python dat2tg.py CORPUS_DIR MFA_TG_DIR OUT_TG_DIR"""
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, r"/home/wags/Documents/ATTTomMara/lib")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import att_env  # noqa: E402,F401  (Linux data paths for att_dat, before it is imported)
from att_dat import PHONES, Dat  # noqa: E402

DAT = Path(r"/home/wags/Documents/ATTTomMara/voices/data51_mara_bundle/en_us/Mara/Mara.dat")
VOWELS = set("aa ae ah ao aw ay eh er ey ih iy ow oy uh uw".split())
MAP = {"pau": "", "brth": "", "nx": "N", "ax": "AH0"}


def arpa(ph):
    if ph in MAP:
        return MAP[ph]
    return ph.upper() + ("1" if ph in VOWELS else "")


def words_tier(tg):
    if not tg.exists():
        return None
    t = tg.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'name = "words".*?(?=item \[|\Z)', t, re.S)
    if not m:
        return None
    return [(float(a), float(b), c) for a, b, c in
            re.findall(r'xmin = ([\d.]+)\s+xmax = ([\d.]+)\s+text = "(.*?)"', m.group(0))]


def write_tg(path, xmax, tiers):
    out = ['File type = "ooTextFile"', 'Object class = "TextGrid"', "", "xmin = 0", f"xmax = {xmax}",
           "tiers? <exists>", f"size = {len(tiers)}", "item []:"]
    for ti, (name, ivs) in enumerate(tiers, 1):
        out += [f"    item [{ti}]:", '        class = "IntervalTier"', f'        name = "{name}"',
                "        xmin = 0", f"        xmax = {xmax}", f"        intervals: size = {len(ivs)}"]
        for k, (a, b, lab) in enumerate(ivs, 1):
            out += [f"        intervals [{k}]:", f"            xmin = {a}", f"            xmax = {b}",
                    f'            text = "{lab}"']
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main():
    corpus, mfa, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    d = Dat(DAT)
    u = d.units
    by_name = defaultdict(list)
    for i in np.nonzero(u["file"] >= 0)[0]:
        by_name[d.rec_names.get(int(u["file"][i]))].append(int(i))
    n_done, n_q = 0, 0
    for wav in sorted(corpus.glob("crys_*.wav")):
        name = wav.stem[5:]
        idx = sorted(by_name.get(name, []), key=lambda i: int(u["start"][i]))
        if not idx:
            continue
        phones = []
        prev_ph, k = None, 0
        for i in idx:
            n = int(u["name"][i])
            ph = PHONES[n // 2] if n // 2 < len(PHONES) else "pau"
            a = int(u["start"][i]) / 1000.0
            b = a + int(u["dur"][i]) / 1000.0
            k = k + 1 if ph == prev_ph else 0
            if k % 2 == 1 and phones and phones[-1][2] == ph:
                phones[-1][1] = b
            else:
                phones.append([a, b, ph])
            prev_ph = ph
        merged = []
        carry = None
        for a, b, ph in phones:
            if ph == "q":
                carry = a if carry is None else carry
                n_q += 1
                continue
            if carry is not None:
                a, carry = carry, None
            lab = arpa(ph)
            if merged and lab == "" and merged[-1][2] == "":
                merged[-1][1] = b
            else:
                merged.append([a, b, lab])
        if carry is not None and merged:
            merged[-1][1] = phones[-1][1]
        xmax = merged[-1][1]
        tiers = [("phones", [(round(a, 4), round(b, 4), lab) for a, b, lab in merged])]
        w = words_tier(mfa / f"{wav.stem}.TextGrid")
        if w:
            tiers.insert(0, ("words", w))
        write_tg(out / f"{wav.stem}.TextGrid", round(xmax, 4), tiers)
        n_done += 1
    print(f"wrote {n_done} TextGrids ({n_q} q halves folded) -> {out}")


if __name__ == "__main__":
    main()
