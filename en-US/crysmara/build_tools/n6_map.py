"""Crystal.dat unit index -> native voice uid. Each VDB split (<stem> or <stem>~k) is found byte-exact inside its
corpus WAV (the PCM16 VDB holds the source's own samples), giving every uid an absolute time in the recording; a
Crystal.dat half-phone maps to the same-label uid whose span overlaps it most.
  python n6_map.py VOICE_DIR CORPUS_DIR OUT.json"""
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, r"/home/wags/Documents/ATTTomMara/lib")
sys.path.insert(0, r"/home/wags/Documents/Speechify/spfy/tools")
import att_env  # noqa: E402,F401  (Linux data paths for att_dat, before it is imported)
from att_dat import PHONES, Dat  # noqa: E402
from gen_pitchmarks_real import load_vin_plain, parse_feat_filenames, vin_chunks  # noqa: E402
from skin_bake import vdb_parts  # noqa: E402

DUMP = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_dump_voice"
MARA_DAT = Path(r"/home/wags/Documents/ATTTomMara/voices/data51_mara_bundle/en_us/Mara/Mara.dat")
CANON = {"nx": "n", "ax": "ah", "ix": "ih", "dx": "t", "el": "l", "en": "n"}


def canon_lab(lb):
    return CANON.get(lb[:-1], lb[:-1]) + lb[-1]


def split_offsets(vdb, corpus):
    buf, chunks, ents = vdb_parts(vdb)
    d = next(o for f, o, s in chunks if f == b"data")
    spans = {n: (ents[i][0], ents[i + 1][0]) for i, (_, n) in enumerate(ents[:-1]) if n}
    by_stem = defaultdict(list)
    for n in spans:
        by_stem[n.split("~")[0]].append(n)
    off, miss = {}, []
    for stem, parts in by_stem.items():
        src = sf.read(str(corpus / f"{stem}.wav"), dtype="int16")[0].astype("<i2").tobytes()
        pos = 0
        for n in parts:
            a, b = spans[n]
            seg = buf[d + a:d + b]
            x = np.frombuffer(seg, dtype="<i2").astype(np.int64)
            key = 128
            o = int(np.argmax(np.convolve(x * x, np.ones(key // 2), mode="valid"))) * 2 if len(x) > key else 0
            o -= o % 2
            probe = seg[o:o + key]
            k = src.find(probe, pos + o)
            hit = None
            while k >= 0:
                s = k - o
                if s % 2 == 0 and src[s:s + len(seg)] == seg:
                    hit = s
                    break
                k = src.find(probe, k + 1)
            if hit is None:
                miss.append(n)
                continue
            off[n] = hit / 2 / 16.0
            pos = hit + len(seg)
    return off, miss


def main():
    vd, corpus, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    vin = vd / f"{vd.name}.vin"
    names = parse_feat_filenames(load_vin_plain(vin), *vin_chunks(load_vin_plain(vin))["feat"])
    rows = subprocess.run([DUMP, "--index", str(vin)], capture_output=True, text=True, check=True).stdout
    idx = np.array([[int(c[0]), int(c[1]), int(c[2]), int(c[3])] for c in
                    (ln.split("\t") for ln in rows.splitlines()[1:])], dtype=np.int64)
    lab = [ln.split("\t")[4] + ("1" if ln.split("\t")[5] == "L" else "2") for ln in rows.splitlines()[1:]]
    clab = [canon_lab(x) for x in lab]
    off, miss = split_offsets(vd / f"{vd.name}16.vdb", corpus)
    print(f"splits located {len(off)}, missed {len(miss)} {miss[:5]}", flush=True)

    d14, d51 = Dat(), Dat(MARA_DAT)
    same = len(d14.units) == len(d51.units) and all(
        np.array_equal(d14.units[f], d51.units[f]) for f in ("start", "dur", "name", "file"))
    print(f"Crystal.dat (1.4) units {len(d14.units)}, Mara.dat (5.1) {len(d51.units)}, identical timing: {same}")
    d = d14
    u = d.units

    n6_by_rec = defaultdict(list)
    for uid, fi, lp, dur in idx:
        nm = names[fi]
        if nm not in off:
            continue
        rec = nm.split("~")[0][5:]
        a = off[nm] + lp
        n6_by_rec[rec].append((a, a + dur, int(uid)))
    for v in n6_by_rec.values():
        v.sort()

    cmap, n_lab, n_any, n_none = {}, 0, 0, 0
    for i in np.nonzero(u["file"] >= 0)[0]:
        rec = d.rec_names.get(int(u["file"][i]))
        cands = n6_by_rec.get(rec)
        if not cands:
            continue
        n = int(u["name"][i])
        if n // 2 >= len(PHONES):
            continue
        ph = PHONES[n // 2]
        want = CANON.get(ph, ph) + str(n % 2 + 1)
        a = int(u["start"][i])
        b = a + int(u["dur"][i])
        starts = np.fromiter((c[0] for c in cands), dtype=np.float64)
        j0 = max(0, int(np.searchsorted(starts, a - 400)))
        best, best_any = (0.0, None), (0.0, None)
        for s, e, uid in cands[j0:]:
            if s > b:
                break
            ov = min(b, e) - max(a, s)
            if ov <= 0:
                continue
            if ov > best_any[0]:
                best_any = (ov, uid)
            if clab[uid] == want and ov > best[0]:
                best = (ov, uid)
        if best[1] is not None:
            cmap[int(i)] = best[1]
            n_lab += 1
        elif best_any[1] is not None:
            cmap[int(i)] = -best_any[1] - 1
            n_any += 1
        else:
            n_none += 1
    print(f"crystal units mapped: label-match {n_lab}, overlap-only {n_any} (stored as -uid-1), none {n_none}")
    pos = {rec: [[round(a, 1), round(b, 1), u] for a, b, u in v] for rec, v in n6_by_rec.items()}
    out.write_text(json.dumps({"map": cmap, "n6_label": lab, "rec_pos": pos}), encoding="utf-8")


if __name__ == "__main__":
    main()
