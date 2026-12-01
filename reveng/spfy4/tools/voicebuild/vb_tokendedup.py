#!/usr/bin/env python3
"""Keep a few recordings of each WORD, drop the rest -- audio, prsl and anchors.

⭐ THE VOICE KNOWS WHICH UNITS ARE WHICH WORD. `ckls`'s `_WORD_` group is a
table of (token -> contiguous uid range), one record per time that word was
spoken, so "this recording of TORNADO" is a first-class object and duplicates
of it can be counted and removed exactly. That is a different cut from
`vb_dedup.py`, which works on phone contexts and cannot see that eleven of its
units are the same word said eleven times.

Two things it buys at once:

  * SIZE -- the duplicate tokens' audio comes out of the VDB
  * IDENTITY -- ranking keeps HER recordings and drops the converted ones
    first, so a word she actually said stops competing with an RVC copy of it

⚠ RANK, DO NOT TRUNCATE. Keeping "the first K" would keep whatever the build
happened to emit first. Occurrences are ordered real-before-converted, then by
distinct recording (so the survivors are not all one bulletin), then by how
close the token's duration is to that word's median -- which drops the rushed
and the dragged before the typical.

⚠ A uid IS ONLY DROPPED IF EVERY `_WORD_` RECORD COVERING IT IS DROPPED.
Records overlap, and a unit that also serves a surviving token has to stay.

The output feeds the two tools that do NOT renumber, which matters: renumbering
moves picks through the anchor scorer's uid arithmetic
(see `vb_selcompact.py`).

    py vb_tokendedup.py --voice donnaf0u --keep 3 --report
    py vb_tokendedup.py --voice donnaf0u --keep 3 --out drop_tok.json
    py vb_vinpatch.py  --voice donnaf0u --name donnatok --drop-uids drop_tok.json
    py vb_compact.py   --voice donnatok --name donnatoks --audio-only \\
        --drop-uids drop_tok.json --drop-unreachable --apply
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_prsl as P     # noqa: E402
import vb_ckls as CK    # noqa: E402
import vb_build1        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BPMS = 8


def vdir(v):
    if v not in L.VOICES:
        L.VOICES = L.discover()
    if v in L.VOICES:
        return L.VOICES[v]
    # A build directory. The arms under test live in /home/wags/ctmp/crsmara_* and are
    # not in the registry; a KeyError there is not a measurement.
    from pathlib import Path
    p = Path(v)
    if sorted(p.glob("*.vin")):
        return p
    raise SystemExit(f"{v}: not a registry voice and no .vin inside")


def vstem(v):
    if v in L.VOICES:
        return v
    from pathlib import Path
    return sorted(Path(v).glob("*.vin"))[0].stem


def load(voice):
    d = vdir(voice)
    voice = vstem(voice)
    vin = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, ud = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])

    def u16(nm):
        return (raw[:, off[nm]].astype(np.int64)
                | (raw[:, off[nm] + 1].astype(np.int64) << 8))

    names = {i: nm for nm, i in vb_build1.phone_index(vin.get(b"feat")).items()}
    l2f = P.labl_to_feat(vin)
    f2n = {l: names.get(f, "?") for l, f in l2f.items()} if l2f else names
    pc = raw[:, off["phone_center"]].astype(np.int64)
    phone = np.array([f2n.get(int(x), "?") for x in pc])

    # file_idx -> recording stem, via the VDB indx names
    import struct
    vdb = V.Riff(V.read_encoded(d / f"{voice}8.vdb"))
    ix = vdb.get(b"indx")
    cnt = struct.unpack_from("<I", ix, 0)[0]
    p, ents = 4, []
    for _ in range(cnt):
        o = struct.unpack_from("<I", ix, p)[0]
        p += 4
        nl = struct.unpack_from("<H", ix, p)[0]
        p += 2
        ents.append(ix[p:p + nl].decode("latin-1", "replace"))
        p += nl
    stem = np.array([ents[int(f)].split("~")[0] if int(f) < len(ents) else "?"
                     for f in u16("file_idx")])
    return vin, n, u16("file_idx"), u16("dur_like"), phone, stem


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnaf0u")
    ap.add_argument("--keep", type=int, default=3,
                    help="occurrences to keep per word token")
    ap.add_argument("--keep-real", type=int, default=None,
                    help="of those, how many must be HER recordings "
                         "(default: all of them if enough exist)")
    ap.add_argument("--min-len", type=int, default=2,
                    help="ignore tokens shorter than this many units")
    ap.add_argument("--group", default="_WORD_")
    ap.add_argument("--rvc-prefix", default="rvc")
    ap.add_argument("--protect", default=None,
                    help="JSON list of uids that must survive (e.g. the picks "
                         "a probe made -- see vb_selcompact.py)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--min-cands", type=int, default=20,
                    help="⭐ no prsl group may fall below this many candidates; "
                         "units come back (her recordings first) until it "
                         "holds. The median SURVIVING pool is 27 and the "
                         "histogram prune caps at 50, so this is the floor "
                         "that keeps selection working. 0 disables")
    ap.add_argument("--demand", default=None,
                    help="JSON {prsl key: request count} from vb_demandmap.py "
                         "over HELD-OUT text. Keys the sample never asked for "
                         "get --cold-floor instead of --min-cands")
    ap.add_argument("--cold-floor", type=int, default=1,
                    help="floor for a context the demand sample never visited")
    ap.add_argument("--token", default=None,
                    help="inspect ONE token: every occurrence, its recording, "
                         "length and rank. This is how you find out whether a "
                         "word the ear flagged has any clean whole take at all")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--sweep", default=None,
                    help="comma list of --keep values: MB saved against worst "
                         "per-phone survival, so the operating point is CHOSEN "
                         "rather than assumed. `--keep 3` drops 65%% of the "
                         "units and leaves /dh/ at 12.7%%")
    a = ap.parse_args()

    vin, n, fi, dur, phone, stem = load(a.voice)
    cb = vin.get(b"ckls")
    if not cb:
        raise SystemExit(f"{a.voice}: no ckls chunk")

    recs = None
    for name, rr in CK.decode_ckls(cb):
        if name == a.group:
            recs = rr
    if recs is None:
        raise SystemExit(f"{a.voice}: no {a.group} group in ckls")
    print(f"{a.voice}: {n:,} units, {len(recs):,} {a.group} records")

    by_tok = defaultdict(list)
    for tok, ss, se, fn in recs:
        if se < ss or ss >= n:
            continue
        if se - ss + 1 < a.min_len:
            continue
        by_tok[tok].append((ss, min(se, n - 1)))
    tot_occ = sum(len(v) for v in by_tok.values())
    print(f"  {len(by_tok):,} distinct tokens, {tot_occ:,} occurrences  "
          f"(median {int(np.median([len(v) for v in by_tok.values()]))} per "
          f"token, max {max(len(v) for v in by_tok.values())})")

    over = {t: v for t, v in by_tok.items() if len(v) > a.keep}
    print(f"  {len(over):,} tokens have more than {a.keep} occurrences, "
          f"{sum(len(v) for v in over.values()) - a.keep*len(over):,} "
          f"occurrences over the line")
    top = sorted(by_tok.items(), key=lambda kv: -len(kv[1]))[:10]
    print("  most repeated tokens: "
          + ", ".join(f"{t} x{len(v)}" for t, v in top))

    protect = set()
    if a.protect:
        j = json.load(open(a.protect, encoding="utf-8"))
        protect = set(j["uids"] if isinstance(j, dict) else j)
        print(f"  protecting {len(protect):,} uids from "
              f"{os.path.basename(a.protect)}")

    rvc_unit = np.array([str(s).startswith(a.rvc_prefix) for s in stem])
    prsl_groups = P.decode_prsl(vin.get(b"prsl")) if vin.get(b"prsl") else []

    demand = None
    if a.demand:
        demand = {int(k): int(v) for k, v in
                  json.load(open(a.demand, encoding="utf-8")).items()}
        visited = sum(1 for k, _c in prsl_groups if demand.get(int(k), 0))
        print(f"  demand: {len(demand):,} keys requested; "
              f"{visited:,} of {len(prsl_groups):,} stored groups visited "
              f"({100.0*visited/max(len(prsl_groups),1):.1f}%), the rest "
              f"floored at {a.cold_floor}")

    def is_rvc(ss):
        return bool(rvc_unit[ss])

    def apply_floor(d):
        """Put units back until no preselection group is under its floor.

        ⭐⭐ WITHOUT THIS, TOKEN DEDUP EATS THE INVENTORY. /dh/ is almost
        entirely "the" (1,985 of 24,962 records), so capping tokens alone
        leaves 12-30% of it whatever the cap -- and those units are what every
        /dh/ CONTEXT selects from, not just the word. Restoration order is the
        token ranking, so what comes back is the best of what was cut, her
        recordings before converted ones.

        A group already thinner than its floor gets everything back, which is
        what stops a cut from making a starved context worse.

        ⚠ --demand LOWERS THE FLOOR FOR CONTEXTS NOTHING ASKS FOR. 64,995 of
        our 93,385 groups are wide fallbacks and only 28.0% of all groups were
        visited by 1,588 held-out Brown sentences, so a flat floor spends the
        budget guarding contexts speech never reaches. UNSEEN IS NOT NEVER --
        the key count was still climbing at the end of that sample -- so
        --cold-floor is a risk dial, not a free win.
        """
        restored = 0
        if a.min_cands <= 0 or not prsl_groups:
            return 0
        for key, cands in prsl_groups:
            cs = [u for u in cands if u < n]
            if not cs:
                continue
            floor = a.min_cands
            if demand is not None and demand.get(int(key), 0) == 0:
                floor = a.cold_floor
            need = floor - sum(1 for u in cs if not d[u])
            if need <= 0:
                continue
            back = sorted((u for u in cs if d[u]),
                          key=lambda u: (1 if rvc_unit[u] else 0, u))
            for u in back[:need]:
                d[u] = False
                restored += 1
        return restored

    def compute(keep):
        keep_recs, drop_recs = [], []
        for tok, occ in by_tok.items():
            if len(occ) <= keep:
                keep_recs.extend(occ)
                continue
            med = float(np.median([int(dur[ss:se + 1].sum())
                                   for ss, se in occ]))
            seen = Counter()
            scored = []
            for ss, se in occ:
                d = int(dur[ss:se + 1].sum())
                seen[str(stem[ss])] += 1
                scored.append((1 if is_rvc(ss) else 0,
                               seen[str(stem[ss])] - 1,
                               abs(d - med), ss, se))
            scored.sort()
            if a.keep_real is not None:
                real = [s for s in scored if s[0] == 0][:a.keep_real]
                rest = [s for s in scored if s not in real][:max(0, keep - len(real))]
                chosen = real + rest
            else:
                chosen = scored[:keep]
            cset = {(s[3], s[4]) for s in chosen}
            for ss, se in occ:
                (keep_recs if (ss, se) in cset else drop_recs).append((ss, se))
        live = np.zeros(n, dtype=bool)
        for ss, se in keep_recs:
            live[ss:se + 1] = True
        cand = np.zeros(n, dtype=bool)
        for ss, se in drop_recs:
            cand[ss:se + 1] = True
        d = cand & ~live
        if protect:
            pm = np.zeros(n, dtype=bool)
            for u in protect:
                if 0 <= int(u) < n:
                    pm[int(u)] = True
            d &= ~pm
        d[0] = d[n - 1] = False

        # ⭐⭐ A CONTEXT FLOOR, or token dedup eats the inventory. /dh/ is
        # almost entirely "the" (1,985 of 24,962 records), so capping tokens
        # alone leaves 12-30% of it whatever the cap -- and those units are
        # what every /dh/ CONTEXT selects from, not just the word "the". So
        # after the token cut, walk `prsl` and put units back until no group is
        # thinner than --min-cands. Restoration order is the token ranking, so
        # what comes back is the best of what was cut.
        #
        # ⚠ AND THE FLOOR CAN BE DEMAND-WEIGHTED. 64,995 of our 93,385 groups
        # are WIDE FALLBACKS and 71.6% of all groups went unvisited by 1,588
        # held-out Brown sentences, so a flat floor spends the whole budget
        # protecting contexts nothing asks for. With --demand, a key the sample
        # never requested falls to --cold-floor instead.
        # ⚠ UNSEEN IS NOT NEVER: the key count was still climbing at the end of
        # that sample (+2,420 over the last 20% of documents), so --cold-floor
        # is a risk dial, not a free win. 1 is aggressive; 3 keeps a pool.
        return d, len(keep_recs), len(drop_recs), apply_floor(d)

    if a.token:
        want = [t for t in by_tok if t.upper() == a.token.upper()]
        if not want:
            near = [t for t in by_tok if a.token.upper() in t.upper()][:12]
            raise SystemExit(f"no token {a.token!r}. near: {near}")
        for t in want:
            occ = by_tok[t]
            print(f"\n  {t!r}: {len(occ)} occurrences")
            print(f"    {'uids':>17s} {'units':>6s} {'ms':>6s}  "
                  f"{'src':<4s} recording")
            rows = []
            for ss, se in occ:
                rows.append((int(dur[ss:se + 1].sum()), ss, se))
            rows.sort()
            for ms_, ss, se in rows:
                print(f"    {ss:>7d}..{se:<7d} {se-ss+1:>6d} {ms_:>6d}  "
                      f"{'rvc' if is_rvc(ss) else 'HER':<4s} {stem[ss]}")
        return 0

    if a.sweep:
        print(f"\n  {'keep':>5s} {'units dropped':>16s} {'audio':>10s} "
              f"{'worst phone':>22s}   {'phones under 50%':>17s}")
        for kv in a.sweep.split(","):
            k = int(kv)
            d, nk, nd, nr = compute(k)
            ms = int(dur[d].sum())
            worst, wn, under = 100.0, "-", 0
            for ph in sorted(set(phone.tolist())):
                m = phone == ph
                tot = int(m.sum())
                if tot < 20:
                    continue
                surv = 100.0 * (tot - int((m & d).sum())) / tot
                if surv < worst:
                    worst, wn = surv, ph
                under += surv < 50.0
            print(f"  {k:>5d} {int(d.sum()):>9,d} "
                  f"{100.0*d.mean():>5.1f}% {ms*BPMS/1e6:>8.1f} MB "
                  f"{wn:>6s} {worst:>5.1f}% survive   {under:>10d}"
                  f"   +{nr:,} back")
        return 0

    keep_recs, drop_recs = [], []
    for tok, occ in by_tok.items():
        if len(occ) <= a.keep:
            keep_recs.extend(occ)
            continue
        med = float(np.median([int(dur[ss:se + 1].sum()) for ss, se in occ]))
        # ⚠ RANK: her recordings first, then one per recording before a second
        # from the same one, then closest to the median duration.
        seen = Counter()
        scored = []
        for ss, se in occ:
            d = int(dur[ss:se + 1].sum())
            seen[str(stem[ss])] += 1
            scored.append((1 if is_rvc(ss) else 0,
                           seen[str(stem[ss])] - 1,
                           abs(d - med), ss, se))
        scored.sort()
        k = a.keep
        if a.keep_real is not None:
            real = [s for s in scored if s[0] == 0][:a.keep_real]
            rest = [s for s in scored if s not in real][:max(0, k - len(real))]
            chosen = real + rest
        else:
            chosen = scored[:k]
        cset = {(s[3], s[4]) for s in chosen}
        for ss, se in occ:
            (keep_recs if (ss, se) in cset else drop_recs).append((ss, se))

    # ⚠ A uid SURVIVES IF ANY SURVIVING RECORD COVERS IT.
    live = np.zeros(n, dtype=bool)
    for ss, se in keep_recs:
        live[ss:se + 1] = True
    cand = np.zeros(n, dtype=bool)
    for ss, se in drop_recs:
        cand[ss:se + 1] = True
    drop = cand & ~live
    if protect:
        pm = np.zeros(n, dtype=bool)
        for u in protect:
            if 0 <= int(u) < n:
                pm[int(u)] = True
        held = int((drop & pm).sum())
        drop &= ~pm
        if held:
            print(f"  {held:,} uids held back by --protect")
    drop[0] = drop[n - 1] = False

    # ⛔⛔ THE CONTEXT FLOOR LIVED ONLY IN compute(), WHICH ONLY --sweep CALLS.
    # This path re-assembles `drop` from scratch and used to apply nothing but
    # --protect, so the drop list that actually got WRITTEN had no scarcity
    # guard at all -- the sweep table advertised a floor the output never had.
    # The fix put a second COPY here, and the copy then silently ignored
    # --demand for a whole measurement. One function, called from both.
    restored = apply_floor(drop)
    print(f"  context floor --min-cands {a.min_cands}: {restored:,} uids put "
          f"back so no preselection group falls below it")

    ms = int(dur[drop].sum())
    print(f"\n  records: {len(keep_recs):,} kept, {len(drop_recs):,} dropped")
    print(f"  units droppable: {int(drop.sum()):,} of {n:,} "
          f"({100.0*drop.mean():.1f}%)   audio {ms/1000:,.0f}s = "
          f"{ms*BPMS/1e6:.1f} MB")
    rvc_u = np.array([str(s).startswith(a.rvc_prefix) for s in stem])
    print(f"    of them converted: {int((drop & rvc_u).sum()):,} "
          f"({100.0*(drop & rvc_u).sum()/max(int(drop.sum()),1):.1f}%)  "
          f"-- the voice keeps {int((~drop & rvc_u).sum()):,} converted units")

    # ⚠ STARVATION CHECK. A per-phone cut this blunt can take the last long
    # example of a rare phone with it, which is what the z>=4 outlier gate did.
    print(f"\n  per-phone survival (worst 14):")
    rows = []
    for ph in sorted(set(phone.tolist())):
        m = phone == ph
        tot = int(m.sum())
        if tot < 20:
            continue
        gone = int((m & drop).sum())
        rows.append((100.0 * gone / tot, ph, tot, gone))
    rows.sort(reverse=True)
    for pct, ph, tot, gone in rows[:14]:
        print(f"    {ph:<5s} {tot:>7,d} units  -{gone:>6,d}  {100-pct:5.1f}% "
              f"survive")

    if a.report and not a.out:
        print("\n  report only -- pass --out to write the drop list")
        return 0
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"uids": sorted(np.nonzero(drop)[0].tolist()),
                       "voice": a.voice, "keep": a.keep,
                       "group": a.group}, f)
        print(f"\n-> {a.out}  ({int(drop.sum()):,} uids)")
        print(f"   py vb_vinpatch.py --voice {a.voice} --name <arm> "
              f"--drop-uids {a.out}")
        print(f"   py vb_compact.py --voice <arm> --name <arm>s --audio-only "
              f"--drop-uids {a.out} --drop-unreachable --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
