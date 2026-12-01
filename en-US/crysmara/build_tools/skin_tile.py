"""Voice skin, step 1: cover each Tom recording's half-phone string with the longest same-take runs of Crystal
half-phones (AT&T Crystal.dat labels), so Tom's in-recording continuations stay inside one Crystal take wherever
a run exists. Writes tiles.json: {tom_file_idx: [[first_uid, n_units, crystal_unit_index], ...]}.
  python skin_tile.py OUT_DIR [--k 6]"""
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from tqdm import tqdm

sys.path.insert(0, r"/home/wags/Documents/ATTTomMara/lib")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import att_env  # noqa: E402,F401  (Linux data paths for att_dat, before it is imported)
from att_dat import Dat, PHONES  # noqa: E402

SPFY = Path(r"/home/wags/Documents/Speechify")
DUMP = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_dump_voice")
CRYSTAL_DAT = Path(r"/home/wags/Documents/ATTTomMara/voices/data51_mara_bundle/en_us/Mara/Mara.dat")
CRYSTAL_WAV = Path(r"/home/wags/Documents/ATTTomMara/voices/rec14/crystal")
ATT_CANON = {"nx": "n", "el": "l", "en": "n"}
TOM_CANON = {"el": ("l",), "en": ("n",), "ix": ("ax", "ih"), "xx": ("pau",)}
BAD_RECS = {"spell1_52.02"}
NARROW = ("mrt1", "drt1", "num1", "spell1")
# SKIN_SETS="wsj,pc": only Crystal recordings whose name starts with one of these (same value in every step)
KEEP_SETS = tuple(s for s in os.environ.get("SKIN_SETS", "").split(",") if s)


def temporal_sides(phones):
    """L/R by time: within a run of one phone the halves alternate starting with L (onset)."""
    out, prev, k = [], None, 0
    for ph in phones:
        k = k + 1 if ph == prev else 0
        out.append("LR"[k % 2])
        prev = ph
    return out


def tom_units():
    """(uid, file, lp, dl, phone, side) with side by time order; the dump's own side column is not time order."""
    out = subprocess.run([str(DUMP), "--index", str(SPFY / "en-US/tom/tom.vin")], capture_output=True,
                         text=True, check=True).stdout.splitlines()[1:]
    rows = [ln.split("\t") for ln in out]
    rows = [(int(c[0]), int(c[1]), int(c[2]), int(c[3]), c[4]) for c in rows]
    by_file = defaultdict(list)
    for r in rows:
        by_file[r[1]].append(r)
    res = []
    for us in by_file.values():
        us.sort(key=lambda r: r[2])
        res += [r + (s,) for r, s in zip(us, temporal_sides([r[4] for r in us]))]
    res.sort()
    return res


def crystal_seqs():
    d = Dat(CRYSTAL_DAT)
    u = d.units
    by_file = defaultdict(list)
    for i in np.nonzero(u["file"] >= 0)[0]:
        by_file[int(u["file"][i])].append(int(i))
    seqs = {}
    for f, idx in by_file.items():
        name = d.rec_names.get(f)
        if not name or name in BAD_RECS or name.startswith(NARROW) or not (CRYSTAL_WAV / f"{name}.wav").exists():
            continue
        if KEEP_SETS and not name.startswith(KEEP_SETS):
            continue
        idx.sort(key=lambda i: int(u["start"][i]))
        phs = []
        for i in idx:
            n = int(u["name"][i])
            ph = PHONES[n // 2] if n // 2 < len(PHONES) else "?"
            phs.append(ATT_CANON.get(ph, ph))
        syms = list(zip(phs, temporal_sides(phs)))
        seqs[f] = (name, idx, syms, [int(u["dur"][i]) for i in idx])
    return seqs


def tile_one(args):
    fidx, units, k = args
    allow = [tuple((p, side) for p in TOM_CANON.get(ph, (ph,))) for _, _, _, _, ph, side in units]
    tiles, i = [], 0
    n = len(units)
    while i < n:
        best = None
        for kk in (k, 4, 2, 1):
            if i + kk > n:
                continue
            cands = set()
            for g in _grams(allow[i:i + kk]):
                cands.update(G_INDEX.get(g, ()))
            if not cands:
                continue
            for f, p in list(cands)[:1500]:
                syms = SEQS[f][2]
                L = kk
                while i + L < n and p + L < len(syms) and syms[p + L] in allow[i + L]:
                    L += 1
                ctx = (p > 0 and i > 0 and syms[p - 1] in allow[i - 1]) + \
                      (p + L < len(syms) and i + L < n and syms[p + L] in allow[i + L])
                cd = SEQS[f][3]
                dmis = sum(abs(np.log(max(cd[p + j], 5) / max(units[i + j][3], 5))) for j in range(L))
                sc = (L, ctx, -dmis)
                if best is None or sc > best[0]:
                    best = (sc, f, p, L)
            break
        if best is None:
            tiles.append([units[i][0], 1, -1])
            i += 1
            continue
        _, f, p, L = best
        tiles.append([units[i][0], L, SEQS[f][1][p]])
        i += L
    return fidx, tiles


def _grams(allowk):
    out = [()]
    for a in allowk:
        out = [g + (s,) for g in out for s in a]
    return out


def _init(seqs, index):
    global SEQS, G_INDEX
    SEQS, G_INDEX = seqs, index


def main():
    out = Path(sys.argv[1])
    k = int(sys.argv[sys.argv.index("--k") + 1]) if "--k" in sys.argv else 6
    out.mkdir(parents=True, exist_ok=True)
    seqs = crystal_seqs()
    print(f"crystal recordings {len(seqs)}, half-phones {sum(len(s[1]) for s in seqs.values()):,}")
    index = defaultdict(list)
    for f, (_, _, syms, _) in seqs.items():
        for kk in (k, 4, 2, 1):
            for p in range(len(syms) - kk + 1):
                index[tuple(syms[p:p + kk])].append((f, p))
    index = dict(index)
    by_file = defaultdict(list)
    for row in tom_units():
        by_file[row[1]].append(row)
    jobs = [(f, sorted(us, key=lambda r: r[2]), k) for f, us in by_file.items()]
    res = {}
    with ProcessPoolExecutor(20, initializer=_init, initargs=(seqs, index)) as ex:
        for f, tiles in tqdm(ex.map(tile_one, jobs, chunksize=16), total=len(jobs)):
            res[f] = tiles
    (out / "tiles.json").write_text(json.dumps({str(f): t for f, t in res.items()}), encoding="utf-8")
    n_units = sum(len(j[1]) for j in jobs)
    lens = [t[1] for ts in res.values() for t in ts]
    miss = sum(t[1] for ts in res.values() for t in ts if t[2] < 0)
    cont = sum(len(j[1]) - 1 for j in jobs)
    seams = sum(len(ts) - 1 for ts in res.values())
    print(f"tom units {n_units:,} in {len(jobs):,} recordings; tiles {len(lens):,}; "
          f"mean tile {np.mean(lens):.2f} hp, median {np.median(lens):.0f}; no match {miss}")
    print(f"tom in-recording continuations {cont:,}: kept inside one Crystal take {1 - seams / cont:.1%}")
    print("tile length histogram:", sorted(Counter(min(x, 20) for x in lens).items()))


if __name__ == "__main__":
    main()
