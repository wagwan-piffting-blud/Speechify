"""Candidate-list (VIN `prsl`) audit: how were a voice's preselection lists made?  Key = left*10000 + centre*100 +
right, half-phone classes (phone*2 + half, neighbours coded with the centre's half). Per voice: list sizes, how many
units are listed at all, whether a list holds exactly the units whose own recording context IS the key, how many of
those it leaves out, the order inside a list, and how the unit-bias flag (unit byte context_cost) relates.
  python prsl_audit.py VOICE_DIR [--usage COUNTS.npz] ..."""
import struct
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

from rank_fit import Voice  # noqa: E402


def groups(vin):
    b = V.Riff(V.read_encoded(vin)).get(b"prsl")
    n = struct.unpack_from("<I", b, 0)[0]
    p, out = 4, {}
    for _ in range(n):
        k, key = struct.unpack_from("<II", b, p)
        out[key] = np.frombuffer(b, "<u4", k - 1, p + 8).astype(np.int64)
        p += 8 + 4 * (k - 1)
    return out


def own_keys(vo):
    """Each unit's own (left, centre, right) key from its recording, anchored on VIN `prsl` half-classes
    so snippet-initial lone second halves (`er_1 | er_0`) never phase-invert adjacent geminate pairs."""
    n = vo.n
    pc, fi = vo.phone_center, vo.file_idx
    half = np.full(n, -1, np.int64)
    prsl_b = getattr(vo, "prsl_raw", None)
    if prsl_b:
        ng = struct.unpack_from("<I", prsl_b, 0)[0]
        p = 4
        for _ in range(ng):
            cnt, k_prsl = struct.unpack_from("<II", prsl_b, p)
            h_true = ((k_prsl // 100) % 100) & 1
            arr = np.frombuffer(prsl_b, "<u4", cnt - 1, p + 8)
            arr = arr[arr < n]
            half[arr] = h_true
            p += 8 + 4 * (cnt - 1)
    same_next = np.r_[(pc[1:] == pc[:-1]) & (fi[1:] == fi[:-1]) & (vo.flag_b[1:] != 0), False]
    i = 0
    while i < n:
        if half[i] >= 0:
            if half[i] == 0 and same_next[i] and half[i + 1] < 0:
                half[i + 1] = 1
                i += 2
                continue
            i += 1
        elif same_next[i] and half[i + 1] != 0:
            half[i], half[i + 1] = 0, 1
            i += 2
        elif same_next[i] and half[i + 1] == 0:
            half[i] = 1
            i += 1
        else:
            i += 1
    key = np.full(n, -1, np.int64)
    for u in range(n):
        h = half[u]
        if h < 0:
            continue
        a, b = (u - 1, u + 2) if h == 0 else (u - 2, u + 1)
        if a < 0 or b >= n or fi[a] != fi[u] or fi[b] != fi[u]:
            continue
        key[u] = (pc[a] * 2 + h) * 10000 + (pc[u] * 2 + h) * 100 + pc[b] * 2 + h
    return key, half


def main():
    usage = None
    if "--usage" in sys.argv:
        usage = np.load(sys.argv[sys.argv.index("--usage") + 1])["counts"]
    for vd in [a for a in sys.argv[1:] if not a.startswith("--") and not a.endswith(".npz")]:
        vin = next(Path(vd).glob("*.vin"))
        vo = Voice(vd)
        g = groups(vin)
        flag = vo.context_cost > 0
        ln = np.array([len(v) for v in g.values()])
        allu = np.concatenate(list(g.values()))
        listed = np.zeros(vo.n, bool)
        listed[allu[allu < vo.n]] = True
        times = np.bincount(allu[allu < vo.n], minlength=vo.n)
        print(f"\n== {vin}: {vo.n} units, {len(g)} lists, {len(allu)} entries; list length median {np.median(ln):.0f} "
              f"mean {ln.mean():.1f} p90 {np.percentile(ln, 90):.0f} max {ln.max()}")
        print(f"   units in at least one list {listed.mean():.1%}; in exactly one {np.mean(times == 1):.1%}; in > 1 "
              f"{np.mean(times > 1):.1%} (max {times.max()})")
        key, half = own_keys(vo)
        print(f"   units with a derivable own key {np.mean(key >= 0):.1%}")
        own = Counter(key[key >= 0].tolist())
        ent = hit = centre = 0
        srt = desc = 0
        for k, v in g.items():
            v = v[v < vo.n]
            ent += len(v)
            hit += int((key[v] == k).sum())
            centre += int(((key[v] // 100) % 100 == (k // 100) % 100).sum())
            if len(v) > 2:
                srt += bool(np.all(np.diff(v) > 0))
                desc += bool(np.all(np.diff(v) < 0))
        multi = int((ln > 2).sum())
        print(f"   list entries whose own recording context IS the list's key {hit / ent:.1%}; same centre half-phone "
              f"{centre / ent:.1%}; lists in ascending uid order {srt / max(multi, 1):.1%}, descending "
              f"{desc / max(multi, 1):.1%}")
        inlist = np.zeros(vo.n, bool)
        for k, v in g.items():
            v = v[v < vo.n]
            inlist[v[key[v] == k]] = True
        haskey = key >= 0
        keyed = haskey & np.isin(key, np.array(list(g.keys())))
        print(f"   units whose own key has a list: {keyed.mean():.1%}; of those, listed under it {inlist[keyed].mean():.1%}"
              f"; units whose own key has NO list {np.mean(haskey & ~keyed):.1%}")
        if flag.any():
            print(f"   unit-bias flag: voice {flag.mean():.1%}; among listed units {flag[listed].mean():.1%}, unlisted "
                  f"{flag[~listed].mean():.1%}; listed-under-own-key {flag[inlist].mean():.1%}; own key has a list but "
                  f"unit left out {flag[keyed & ~inlist].mean():.1%}")
            pos = Counter()
            tot = Counter()
            for v in g.values():
                v = v[v < vo.n]
                if len(v) < 4:
                    continue
                q = np.minimum((np.arange(len(v)) * 4) // len(v), 3)
                for qq in range(4):
                    pos[qq] += int(flag[v[q == qq]].sum())
                    tot[qq] += int((q == qq).sum())
            print("   flagged share by position in the list (quarters, first to last): "
                  + "  ".join(f"{pos[q] / max(tot[q], 1):.1%}" for q in range(4)))
        sizes = Counter()
        for k, v in g.items():
            sizes[(min(own.get(k, 0), 60) // 10 * 10, min(len(v), 60) // 10 * 10)] += 1
        print("   own-context units available (rows, by 10) vs list length (cols, by 10), list counts:")
        cols = sorted({c for _, c in sizes})
        print("        " + "".join(f"{c:7}" for c in cols))
        for r in sorted({r for r, _ in sizes}):
            print(f"   {r:4} " + "".join(f"{sizes.get((r, c), 0):7}" for c in cols))
        if usage is not None and len(usage) == vo.n:
            used = usage > 0
            print(f"   usage scan: used {used.mean():.1%}; flagged among used {flag[used].mean():.1%}, never used "
                  f"{flag[~used].mean():.1%}; never-used among flagged {(~used)[flag].mean():.1%}, unflagged "
                  f"{(~used)[~flag].mean():.1%}")
            print(f"   rule flag = never used: precision {flag[~used].mean():.1%} recall {(~used)[flag].mean():.1%} "
                  f"accuracy {((~used) == flag).mean():.1%}")
            for lo, hi in ((1, 1), (2, 4), (5, 19), (20, 99), (100, 10 ** 9)):
                m = (usage >= lo) & (usage <= hi)
                print(f"      used {lo}-{hi if hi < 10 ** 9 else '+'} times: {int(m.sum()):6} units, flagged "
                      f"{flag[m].mean():.1%}, listed {listed[m].mean():.1%}")
            print(f"   listed among used {listed[used].mean():.1%}, among never used {listed[~used].mean():.1%}")


if __name__ == "__main__":
    main()
