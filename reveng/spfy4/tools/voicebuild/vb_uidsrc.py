#!/usr/bin/env python3
"""uid -> where it was cut from, and what the ALIGNER called it there.

`vb_worduids` goes word -> uids. This is the inverse, and it is the one you
want when a trace hands you a uid and you need to know what sound is actually
in it. It resolves

    uid -> file_idx -> indx entry -> stem + chunk start
        -> abs_ms -> the word AND phone tier of that recording's TextGrid

and prints the aligner's label beside the unit table's own `phone_center`.

⚠ THOSE TWO CAN DISAGREE, and the disagreement is not automatically a bug: a
vendor voice admits a unit into a NEIGHBOURING phone's preselection context on
purpose (tom 10.2% of units, jill 0%). What IS a bug is the unit table naming
a phone the audio does not contain -- that is a mislabel, and it selects a
wrong sound into a slot no gate can see. The `phone_center` column here is the
unit table's claim; the `tg phone` column is the aligner's. Read them together.

⭐ COMPACTED ARMS RESOLVE THROUGH `<voice>.prov.json`. The `abs_ms` below is
reconstructed from the indx offsets, which only holds while the VDB still lays
each recording out contiguously -- `vb_compact` repacks the audio and rewrites
local_pos, so on a compacted arm every lookup used to land elsewhere in the
recording and EVERY row reported a mislabel. That is a tool artefact and it
looks exactly like a catastrophic build bug. `vb_compact` now writes a uid map
beside the arm and `Src` follows it back to the root voice, so a compacted arm
resolves exactly as well as its parent. `Src.prov` is None when there is none.

    py vb_uidsrc.py --voice crsmara2 --uids 92058,92059,93004,93005
    py vb_uidsrc.py --voice crsmara2 --phone en --sample 40
"""
import argparse
import os
import struct
import sys
from collections import Counter

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO             # noqa: E402
import vb_vin as V                 # noqa: E402
import vb_listen as L              # noqa: E402
import vb_prsl as P                # noqa: E402
import vb_build1                   # noqa: E402
from vb_slotsrc import tg_tiers    # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

CORPUS = REPO / "reveng" / "en-US" / "donnart" / "output"
BPMS = 8.0          # u-law bytes per ms at 8 kHz


class Src:
    def __init__(self, voice, tg, _depth=0):
        from pathlib import Path
        d = L.VOICES[voice]
        self.voice = voice
        riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
        idx = vb_build1.phone_index(riff.get(b"feat"))
        # ⚠⚠ `phone_center` IS IN LABL SPACE, NOT FEAT SPACE. ccos carries its
        # own label list and the unit record indexes THAT; prsl/mean hp_class
        # are in feat order. The two are permutations of the same 46 names and
        # they differ for tom-derived voices on exactly five very common
        # phones -- the dx/d/dh 3-cycle and the er/en swap (vb_build1.py:523).
        # Decoding phone_center as a feat id therefore reports `er` audio as
        # `en`, `d` as `dh`, and a flap as `d`, which looks EXACTLY like a
        # systematic mislabel in the build and is not one. jill's two orders
        # coincide, so a jill-only control CANNOT catch this.
        f2n = {i: nm for nm, i in idx.items()}
        l2f = P.labl_to_feat(riff)
        self.l2f = l2f
        self.names = {l: f2n.get(f, f"?{f}") for l, f in l2f.items()} \
            if l2f else f2n
        ver, ud = V.unit_version(riff)
        stride = V.UNIT_LAYOUT[ver]["size"]
        self.n = len(ud) // stride
        raw = np.frombuffer(ud, dtype=np.uint8,
                            count=self.n * stride).reshape(self.n, stride)
        off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
        self.raw, self.off = raw, off
        self.pc = raw[:, off["phone_center"]].astype(np.int32)
        self.fi = (raw[:, off["file_idx"]].astype(np.int64)
                   | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8))
        self.lp = (raw[:, off["local_pos"]].astype(np.int64)
                   | (raw[:, off["local_pos"] + 1].astype(np.int64) << 8))
        self.dur = (raw[:, off["dur_like"]].astype(np.int64)
                    | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))

        vdb = V.Riff(V.read_encoded(d / f"{voice}8.vdb"))
        ix = vdb.get(b"indx")
        cnt = struct.unpack_from("<I", ix, 0)[0]
        p, ents = 4, []
        for _ in range(cnt):
            o = struct.unpack_from("<I", ix, p)[0]
            p += 4
            nl = struct.unpack_from("<H", ix, p)[0]
            p += 2
            ents.append((o, ix[p:p + nl].decode("latin-1", "replace")))
            p += nl
        self.ents = ents
        self.base = {}
        for o, nm in ents:
            stem = nm.split("~")[0]
            if stem and (stem not in self.base or o < self.base[stem]):
                self.base[stem] = o
        self.tgd = Path(tg)
        self.cache = {}

        # ⭐ FOLLOW THE COMPACTION MAP. `self.geo` is the voice whose VDB is
        # still laid out the way the build wrote it -- itself for an
        # uncompacted arm, the root voice otherwise -- and `self.to_geo` takes
        # this arm's uid there. Everything positional (stem, abs_ms, the
        # TextGrid lookup) goes through `geo`; everything the unit record
        # states (phone_center, dur_like) stays local, because `vb_compact`
        # copies those bytes verbatim.
        self.prov = None
        self.geo = self
        self.to_geo = None
        pf = d / f"{voice}.prov.json"
        if pf.is_file() and _depth < 8:
            import json
            self.prov = json.loads(pf.read_text(encoding="utf-8"))
            root = self.prov["root"]
            if root in L.VOICES and root != voice:
                self.geo = Src(root, tg, _depth + 1)
                self.to_geo = np.asarray(self.prov["to_root"], dtype=np.int64)
                if len(self.to_geo) != self.n:
                    raise SystemExit(
                        f"{voice}.prov.json maps {len(self.to_geo):,} uids but "
                        f"the unit table has {self.n:,} -- the map is stale")

    def geo_uid(self, u):
        """this arm's uid -> the uid in `self.geo`, or -1."""
        if self.to_geo is None:
            return int(u)
        if u < 0 or u >= len(self.to_geo):
            return -1
        return int(self.to_geo[u])

    def tiers(self, stem):
        if stem not in self.cache:
            t = tg_tiers(self.tgd / f"{stem}.TextGrid")
            self.cache[stem] = t or {}
        return self.cache[stem]

    def where(self, u):
        """uid -> (stem, abs_ms) in the SOURCE recording, or None.

        ⚠ `local_pos` is an offset inside the unit's indx ENTRY and the build
        splits each recording into entries at gaps > 5 ms, so the entry's own
        offset has to be added back before the TextGrid can be indexed.
        """
        g = self.geo
        gu = self.geo_uid(u)
        if gu < 0 or gu >= g.n:
            return None
        f = int(g.fi[gu])
        if f >= len(g.ents):
            return None
        o, nm = g.ents[f]
        stem = nm.split("~")[0]
        if stem not in g.base:
            return None
        return stem, (o - g.base[stem]) / BPMS + int(g.lp[gu])

    def stem(self, u):
        w = self.where(u)
        return w[0] if w else None

    def rows_in_rec(self):
        """{uid: index of this unit within its recording}, in GEO order.

        The build emits one unit per segmentation row, in order, so unit k of a
        recording IS row k -- but only while no unit has been dropped. On a
        compacted arm the k-th SURVIVOR is not row k, so the rank has to be
        taken in geo space and then carried back.
        """
        from collections import defaultdict
        g = self.geo
        per = defaultdict(list)
        for u in range(self.n):
            gu = self.geo_uid(u)
            if gu < 0 or gu >= g.n:
                continue
            f = int(g.fi[gu])
            if f < len(g.ents):
                per[g.ents[f][1].split("~")[0]].append((gu, u))
        out = {}
        if self.to_geo is None:
            for stem, pairs in per.items():
                for i, (_gu, u) in enumerate(sorted(pairs)):
                    out[u] = i
            return out
        # rank must count the units that were DROPPED too, so walk geo space
        gper = defaultdict(list)
        for gu in range(g.n):
            f = int(g.fi[gu])
            if f < len(g.ents):
                gper[g.ents[f][1].split("~")[0]].append(gu)
        rank = {}
        for stem, gus in gper.items():
            for i, gu in enumerate(sorted(gus)):
                rank[gu] = i
        for stem, pairs in per.items():
            for gu, u in pairs:
                out[u] = rank.get(gu, 0)
        return out

    def at(self, u):
        """-> dict or None"""
        if u >= self.n:
            return None
        w = self.where(u)
        if w is None:
            return None
        stem, abs_ms = w
        t = abs_ms / 1000.0
        tt = self.tiers(stem)
        word = phone = None
        pspan = None
        for wa, wb, wt in tt.get("words", []):
            if wa <= t < wb:
                word = wt.strip()
                break
        # ⛔⛔ SAMPLE THE PHONE TIER AT THE UNIT'S MIDPOINT, NOT ITS START.
        #
        # A unit is a HALF-PHONE, so a first-half unit begins exactly ON a
        # phone boundary and `pa <= t < pb` resolves that tie to whichever
        # interval the comparison happens to favour -- usually the PREVIOUS
        # phone. The midpoint is interior by construction and cannot tie.
        #
        # This one line was the entire "25.8% mislabel rate". Measured on
        # crsmaraA, 4,250 sampled real-recording units:
        #
        #     sampled at unit START     75.4%
        #     sampled at unit MIDPOINT  97.4%
        #
        # and the failures were 0.5%-agreeing where the tie went the wrong way
        # against 98.7% where it did not. The corpus was never 25% mislabelled;
        # the audit was reading one interval to the left. It looked like a
        # corpus defect because it grew with position -- later phones are
        # shorter and boundaries denser, so ties are commoner.
        #
        # ⚠ `t` stays the unit's START, which is its real position; only the
        # LOOKUP moves.
        t_look = t + (int(self.dur[u]) / 2000.0)
        for pa, pb, pt in tt.get("phones", []):
            if pa <= t_look < pb:
                phone = pt.strip()
                pspan = (pa, pb)
                break
        return {"uid": u, "stem": stem, "t": t, "word": word,
                "phone": phone, "pspan": pspan,
                "pc": int(self.pc[u]), "pcname": self.names.get(int(self.pc[u])),
                "dur": int(self.dur[u]), "file_idx": int(self.fi[u]),
                "local_pos": int(self.lp[u]), "geo_uid": self.geo_uid(u),
                "has_tg": bool(tt.get("phones"))}


def norm(p):
    """MFA arpa label -> bare phone, e.g. ER0 -> er, '' -> None."""
    if not p:
        return None
    s = "".join(c for c in p if not c.isdigit()).lower()
    return s or None


def audit_all(s):
    """Every phone_center value vs what the aligner says there.

    Grouped by recording and bisected rather than scanned, because the naive
    per-unit linear scan over the phone tier is 280k x thousands.
    """
    import bisect
    from collections import defaultdict

    by_stem = defaultdict(list)
    unresolved = 0
    for u in range(s.n):
        w = s.where(u)
        if w is None:
            unresolved += 1
            continue
        by_stem[w[0]].append((w[1] / 1000.0, u))

    tally = defaultdict(Counter)
    no_tg = 0
    for stem, rows in by_stem.items():
        ph = s.tiers(stem).get("phones", [])
        if not ph:
            no_tg += len(rows)
            continue
        starts = [p[0] for p in ph]
        for t, u in rows:
            i = bisect.bisect_right(starts, t) - 1
            if i < 0 or t >= ph[i][1]:
                tally[int(s.pc[u])]["(gap)"] += 1
                continue
            tally[int(s.pc[u])][norm(ph[i][2]) or "(none)"] += 1

    print(f"resolved {sum(sum(c.values()) for c in tally.values()):,} units "
          f"against a phone tier   ({no_tg:,} no TextGrid, "
          f"{unresolved:,} unresolvable)\n")
    hdr = (f"  {'idx':>3s} {'table says':<10s} {'n':>7s}  {'agree':>7s}  "
           f"{'aligner ACTUALLY says (top 3)'}")
    print(hdr)
    print("  " + "-" * (len(hdr) + 12))
    bad = []
    for i in sorted(tally):
        c = tally[i]
        tot = sum(c.values())
        nm = s.names.get(i, f"?{i}")
        ok = c.get(nm, 0)
        pct = 100.0 * ok / tot if tot else 0.0
        top = "  ".join(f"{k} {100.0 * v / tot:.0f}%"
                        for k, v in c.most_common(3))
        flag = ""
        if tot >= 20 and pct < 50.0:
            flag = "   ⛔"
            bad.append((i, nm, tot, pct, c.most_common(1)[0][0]))
        print(f"  {i:>3d} {nm:<10s} {tot:>7,d}  {pct:>6.2f}%  {top}{flag}")

    if bad:
        print(f"\n⛔ {len(bad)} phone(s) where the table's own label is the "
              f"MINORITY reading of its audio:")
        for i, nm, tot, pct, mode in bad:
            tgt = [j for j, x in s.names.items() if x == mode]
            print(f"    index {i:>3d} labelled {nm!r:<8s} n={tot:<7,d} "
                  f"agree {pct:5.2f}%   audio is mostly {mode!r}"
                  + (f" (index {tgt[0]})" if tgt else ""))
        print("\n  A pair that maps onto each other is a TRANSPOSITION in the "
              "build's\n  phone table -- selection still works if `prsl` "
              "carries the right\n  context, but every per-phone STATISTIC "
              "keyed on phone_center is wrong.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="crsmara2")
    ap.add_argument("--uids", default=None)
    ap.add_argument("--phone", default=None,
                    help="audit every unit whose phone_center is this phone")
    ap.add_argument("--all", action="store_true",
                    help="audit EVERY phone: what does the aligner say for "
                         "each phone_center value?")
    ap.add_argument("--sample", type=int, default=30)
    ap.add_argument("--tg", default=str(CORPUS / "audio_tg_sfix3"))
    a = ap.parse_args()

    s = Src(a.voice, a.tg)
    print(f"{a.voice}: {s.n:,} units, {len(s.ents):,} indx entries over "
          f"{len(s.base):,} recordings")
    if s.prov:
        print(f"  compacted: resolving through {' -> '.join(s.prov['chain'])}"
              f"  (root {s.prov['root']}, {s.prov['n_root']:,} units)")
    print()

    if a.uids:
        hdr = (f"  {'uid':>7s}  {'pc':>4s} {'unit says':<10s} "
               f"{'tg phone':<10s} {'word':<16s} {'dur':>5s}  stem @ t")
        print(hdr)
        print("  " + "-" * (len(hdr) - 2))
        for tok in a.uids.split(","):
            u = int(tok)
            r = s.at(u)
            if not r:
                print(f"  {u:>7d}  (no source: converted render or bad idx)")
                continue
            tgp = r["phone"] or "-"
            flag = ""
            if norm(tgp) and norm(tgp) != r["pcname"]:
                flag = f"   ⛔ MISLABEL: audio is {norm(tgp)}"
            print(f"  {u:>7d}  {r['pc']:>4d} {r['pcname'] or '?':<10s} "
                  f"{tgp:<10s} {(r['word'] or '-'):<16s} {r['dur']:>5d}  "
                  f"{r['stem']} @ {r['t']:.3f}{flag}")
        return 0

    if a.phone:
        want = {i for i, nm in s.names.items() if nm == a.phone}
        if not want:
            print(f"no phone named {a.phone!r}")
            return 2
        pid = want.pop()
        uids = np.nonzero(s.pc == pid)[0]
        print(f"phone_center == {a.phone} (index {pid}): {len(uids):,} units")
        agree = Counter()
        no_tg = 0
        shown = 0
        for u in uids:
            r = s.at(int(u))
            if not r or not r["has_tg"]:
                no_tg += 1
                continue
            g = norm(r["phone"])
            agree[g or "(none)"] += 1
            if g != a.phone and shown < a.sample:
                print(f"    uid {r['uid']:<7d} unit says {a.phone:<4s} "
                      f"aligner says {str(r['phone']):<8s} "
                      f"word={r['word']!r:<18s} {r['stem']} @ {r['t']:.3f}")
                shown += 1
        tot = sum(agree.values())
        print(f"\n  {tot:,} resolved to a TextGrid phone "
              f"({no_tg:,} had none -- converted renders)")
        if tot:
            print(f"  aligner agrees ({a.phone}): "
                  f"{agree.get(a.phone, 0):,} "
                  f"({100.0 * agree.get(a.phone, 0) / tot:.2f}%)")
            print("  what the aligner ACTUALLY says there:")
            for k, v in agree.most_common(12):
                print(f"      {k:<10s} {v:>7,d}  {100.0 * v / tot:5.2f}%")
        return 0

    if a.all:
        return audit_all(s)

    print("pass --uids, --phone or --all")
    return 2


if __name__ == "__main__":
    sys.exit(main())
