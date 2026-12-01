"""Donna gold with pool-verification candidates. Same tracer as ATTTomMara tools/eval/donna_units.py (MFA half-phone
midpoints -> landmark runs -> att_map v14 -> Crystal unit), but every half-phone keeps the units of ALL runs with
>= --min-votes covering it ("pv", by votes), and "unit" is the top run's unit only when that run has >= 10 votes
(the shipped gold, unchanged). donna_census.align() resolves "pv" against the slot's pool (tracer_calib.py: >= 3 votes
+ pool check = 99% exact on our renders, false accept <= 0.2% with the true unit missing).
  python gold_pv.py OUT.json [--min-votes 3]"""
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("ATTTOMMARA_SPFY2", "/home/wags/ctmp/s215/wbm_spfy2")
os.environ.setdefault("ATTTOMMARA_CRS", "/mnt/d/__crs")
os.environ.setdefault("ATTTOMMARA_ATT14", "/home/wags/ctmp/att14")
sys.path[:0] = ["/home/wags/Documents/ATTTomMara/lib", "/home/wags/Documents/ATTTomMara/lib/spfy",
                "/home/wags/Documents/ATTTomMara/tools/eval"]
import donna_units as D  # noqa: E402

MIN_VOTES = 3


def one(tg):
    stem = tg.stem
    rs = [r for r in D.G["runs"].get(stem, []) if r["votes"] >= MIN_VOTES and "file" in r]
    if not rs or not (D.ORC / f"{stem}.v3.txt").exists():
        return []
    ws, ph = D.tiers(tg)
    aw = D.att_words(stem)
    sm = D.difflib.SequenceMatcher(a=[w for _, _, w in ws], b=[w for w, _ in aw], autojunk=False)
    att_seq, pos_of = [], {}
    for j, (w, p) in enumerate(aw):
        pos_of[j] = len(att_seq)
        att_seq += p
    out = []
    for a0, b0, n in sm.get_matching_blocks():
        for k in range(n):
            wi, aj = a0 + k, b0 + k
            a, b, w = ws[wi]
            wp = [p for p in ph if p[0] >= a - 1e-6 and p[1] <= b + 1e-6]
            ap = aw[aj][1]
            if len(wp) != len(ap):
                continue
            base = pos_of[aj]
            for pk, (pa, pb, lab) in enumerate(wp):
                for half, (qa, qb) in enumerate(((pa, (pa + pb) / 2), ((pa + pb) / 2, pb))):
                    mid = (qa + qb) / 2
                    cover = sorted((r for r in rs if r["clip_t"][0] / 8000 <= mid <= r["clip_t"][1] / 8000),
                                   key=lambda r: -r["votes"])
                    if not cover:
                        continue
                    units = []
                    for r in cover:
                        ft = r["file_t"][0] / 8000 + (mid - r["clip_t"][0] / 8000)
                        u = D.unit_at(r["file"], ft)
                        if u >= 0 and u not in units:
                            units.append(u)
                    if not units:
                        continue
                    top = cover[0]
                    top_u = D.unit_at(top["file"], top["file_t"][0] / 8000 + (mid - top["clip_t"][0] / 8000))
                    i = base + pk
                    ctx = [att_seq[x] if 0 <= x < len(att_seq) else "-" for x in range(i - 2, i + 3)]
                    out.append({"stem": stem, "wi": wi, "ai": i, "word": w, "k": pk, "half": half + 1,
                                "phone": ap[pk], "ctx5": ctx, "unit": top_u if top["votes"] >= D.VOTES else -1,
                                "votes": top["votes"], "pv": units})
    return out


def main():
    global MIN_VOTES
    out = Path(sys.argv[1])
    if "--min-votes" in sys.argv:
        MIN_VOTES = int(sys.argv[sys.argv.index("--min-votes") + 1])
    tgs = sorted(D.DONNA.glob("*.TextGrid"))
    with ProcessPoolExecutor(20, initializer=D.init) as ex:
        rows = [r for rr in ex.map(one, tgs) for r in rr]
    out.write_text(D.json.dumps(rows))
    top = sum(r["unit"] >= 0 for r in rows)
    print(f"{len(rows)} half-phones with a >= {MIN_VOTES}-vote run; {top} with a >= {D.VOTES}-vote top run "
          f"(shipped gold semantics); {len(rows) - top} pool-verification only")


if __name__ == "__main__":
    main()
