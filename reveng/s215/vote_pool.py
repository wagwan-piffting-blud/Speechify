"""RESULT 2026-11-27: this does NOT work as it stands. "warning|for|$", 60 instances: without --base a few units that
score high on any audio lead everywhere; with --base 40 the count vote's units come out at pooled ranks 1-36 of
6-18 thousand but are not singled out, and one (329397, 12 votes) is at rank 17196: the pass-1 score looks only at
the EXPECTED start, and it is the path decode's time tracking that makes a read good. Pooling has to be done on
forced path scores (candidate sequence A against B through the same word, summed over recordings), not here.

Reading the archive by POOLED evidence: the soft form of the vote.
vote_decode.py keeps one answer per recording (the decoder's pick) and counts them; most of what a noisy recording
knows is lost in that step (a single read is right 31% inside a word, 9% at its first half-phone). Here every
instance of a recurring context gives each unit of the half-phone's sound a score (the decoder's pass 1: best
evidence in the search window), the scores are put on one scale per instance (z over the pool) and ADDED over the
instances. No path, no staying bonus: each half-phone on its own.
  test PATTERN   the contexts whose key matches the regex: per half-phone the pooled top 3 (z = summed z / sqrt(n)),
                 next to the count vote, the unit of the confirmed runs there (--gap, --old-fe) and the selector's pick
  S215_VD=VOICE MTCUF_DATA=... MTCUF_WAYBACK=FA_DIR [RUN_SHIFT_MS=-36] python vote_pool.py test FE_DIR VOTE_DIR PATTERN
        [--max 48] [--gap GAP_DIR --old-fe OLD_FE] [--picks PICKS.json] [--show 3]"""
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_dense as WD  # noqa: E402
import wb_tile as W  # noqa: E402
from wb_tile import M  # noqa: E402

from break_forms import parse  # noqa: E402
from run_verify import arg  # noqa: E402
from vote_decode import keys_of  # noqa: E402

SHIFT = float(os.environ.get("RUN_SHIFT_MS", 0)) / 1000.0


def instances(fe_dir, want):
    """{key: [(stem, front-end word index)]}, spread over the recordings"""
    out = {}
    for p in sorted(fe_dir.glob("*.fe")):
        fw, _ = WD.fe_words(p)
        for i, k in enumerate(keys_of(fw)):
            if k in want:
                out.setdefault(k, {}).setdefault(p.stem.rsplit("_", 1)[0], []).append((p.stem, i))
    res = {}
    for k, recs in out.items():
        lists, take, depth = [recs[r] for r in sorted(recs)], [], 0
        while any(depth < len(v) for v in lists):
            take += [v[depth] for v in lists if depth < len(v)]
            depth += 1
        res[k] = take
    return res


def pooled(key, inst, fe_dir, mx):
    """-> pools per half-phone, summed z per pool unit per half-phone, instances used, per-instance info"""
    tot, pools, n, used = None, None, 0, []
    cache = {}
    for stem, i in inst:
        if n >= mx:
            break
        if stem not in cache:
            try:
                fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
                words, _ = W.tg_tiers(stem)
                x, _ = sf.read(W.WAYBACK / f"{stem}.wav", dtype="float32")
            except (OSError, RuntimeError):
                cache[stem] = None
                continue
            cache = {stem: (fw, words, {a: b for ch in WD.chunks(fw, words) for a, b in ch}, M.bandpass(x if x.ndim == 1 else x.mean(axis=1)))}
        if cache[stem] is None:
            continue
        fw, words, f2g, obs = cache[stem]
        if i not in f2g:
            continue
        j = f2g[i]
        ph, p0 = fw[i][1], fw[i][3]
        a, b = words[j][1] + SHIFT, words[j][2] + SHIFT
        if b - a < 0.03 or a < 0.06 or b * 8000 + 4000 > len(obs):
            continue
        labels, starts = WD.word_positions(ph, a, b, [])
        try:
            _, sums, pl = W.evidence_sums(obs, labels, np.asarray(starts, np.int64))
        except RuntimeError:
            continue
        z = [(s - s.mean()) / (s.std() + 1e-9) for s in sums]
        if tot is None:
            tot, pools = z, pl
        elif all(len(a_) == len(b_) for a_, b_ in zip(tot, z)):
            tot = [a_ + b_ for a_, b_ in zip(tot, z)]
        else:
            continue
        n += 1
        used.append((stem, p0))
    return pools, tot, n, used


def baseline(key, fe_dir, per_phone):
    """{(phone, half): (mean z per pool unit, n)} from OTHER words that hold the same sounds: what each unit scores
    on audio of its sound that is not this context. Some units score high on anything; only the excess counts."""
    word, sounds = key.split("|")[1], key.split("|")[3].split()
    need = {p: [] for p in set(sounds)}
    for f in sorted(fe_dir.glob("*.fe"), key=lambda p: hash(p.stem) % 9973):
        if all(len(v) >= per_phone for v in need.values()):
            break
        fw, _ = WD.fe_words(f)
        for i, (w, ph, _, _) in enumerate(fw):
            if w == word or not w:
                continue
            for p in set(ph) & set(need):
                if len(need[p]) < per_phone and not any(s == f.stem for s, _ in need[p]):
                    need[p].append((f.stem, i))
    acc = {}
    for p, lst in need.items():
        for stem, i in lst:
            try:
                fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
                words, _ = W.tg_tiers(stem)
                x, _ = sf.read(W.WAYBACK / f"{stem}.wav", dtype="float32")
            except (OSError, RuntimeError):
                continue
            f2g = {a: b for ch in WD.chunks(fw, words) for a, b in ch}
            if i not in f2g:
                continue
            obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
            ph = fw[i][1]
            a, b = words[f2g[i]][1] + SHIFT, words[f2g[i]][2] + SHIFT
            if b - a < 0.03 or a < 0.06 or b * 8000 + 4000 > len(obs):
                continue
            labels, starts = WD.word_positions(ph, a, b, [])
            try:
                _, sums, _ = W.evidence_sums(obs, labels, np.asarray(starts, np.int64))
            except RuntimeError:
                continue
            for q, name in enumerate(ph):
                if name == p:
                    for half in (0, 1):
                        s = sums[2 * q + half]
                        z = (s - s.mean()) / (s.std() + 1e-9)
                        t = acc.setdefault((p, half), [np.zeros(len(z)), 0])
                        if len(t[0]) == len(z):
                            t[0] += z
                            t[1] += 1
    return {k: (v[0] / max(v[1], 1), v[1]) for k, v in acc.items()}


def main():
    fe_dir, vd, pat = Path(sys.argv[2]), Path(sys.argv[3]), re.compile(sys.argv[4])
    mx, show = int(arg("--max", 48)), int(arg("--show", 3))
    ctx = json.loads((vd / "contexts.json").read_text())
    want = {k for k in ctx if pat.search(k)}
    inst = instances(fe_dir, want)
    picks = json.loads(Path(arg("--picks", "")).read_text()) if arg("--picks", "") else {}
    gap, old_fe = arg("--gap", ""), arg("--old-fe", "")
    ids = {ctx[k]: k for k in want}
    votes = {}
    for f in (vd / "reads").glob("*.npy"):
        try:
            r = np.load(f)
        except (ValueError, EOFError, OSError):
            continue
        for c, p0, h, u, cf in r[np.isin(r[:, 0], list(ids))].tolist() if len(r) else []:
            if u >= 0:
                votes.setdefault((ids[c], h), Counter())[u] += 1
    M.lib()
    M.set_threads(int(arg("--threads", 8)))
    for key in sorted(inst, key=lambda k: -len(inst[k]))[:show]:
        pools, tot, n, used = pooled(key, inst[key], fe_dir, mx)
        if not n:
            continue
        conf, sel = {}, {}
        for stem, p0 in used:
            for h in range(len(tot)):
                pk = picks.get(stem, {}).get(str(2 * p0 + h))
                if pk:
                    sel.setdefault(h, Counter())[pk[0]] += 1
            g = Path(gap) / f"{stem}.json" if gap else None
            if g and g.exists() and (Path(old_fe) / f"{stem}.fe").exists() and \
                    [w[1] for w in parse(Path(old_fe) / f"{stem}.fe")[0]] == [w[1] for w in parse(fe_dir / f"{stem}.fe")[0]]:
                a = {s0 + j: u0 + j for s0, u0, k in json.loads(g.read_text())["anchors"] for j in range(k)}
                for h in range(len(tot)):
                    if 2 * p0 + h in a:
                        conf.setdefault(h, Counter())[a[2 * p0 + h]] += 1
        print(f"{key}   ({len(inst[key])} instances, {n} pooled)")
        base = baseline(key, fe_dir, int(arg("--base", 0))) if int(arg("--base", 0)) else {}
        sounds = key.split("|")[3].split()
        for h, (p, t) in enumerate(zip(pools, tot)):
            b = base.get((sounds[h // 2], h % 2))
            if b is not None and len(b[0]) == len(t):
                # excess of the context's mean z over the unit's mean z elsewhere, on a robust scale over the pool
                d = t / n - b[0]
                t = (d - np.median(d)) / (1.4826 * np.median(np.abs(d - np.median(d))) + 1e-9) * np.sqrt(n)
            o = np.argsort(-t)[:3]
            line = f"   half-phone {h} ({len(p)} units{'' if b is None else f', baseline {b[1]}'}): pooled " + ", ".join(f"{int(p[q])} z {t[q] / np.sqrt(n):.1f}" for q in o)
            v = votes.get((key, h))
            line += "   | count vote " + (", ".join(f"{u} x{c} (pooled rank {int((t > t[list(p).index(u)]).sum()) + 1})" for u, c in v.most_common(2)) if v else "-")
            if h in conf:
                u, c = conf[h].most_common(1)[0]
                rank = int((t > t[list(p).index(u)]).sum()) + 1 if u in set(p.tolist()) else -1
                line += f"   | confirmed runs {u} x{c} (pooled rank {rank})"
            if h in sel:
                line += "   | selector " + ", ".join(f"{u} x{c}" for u, c in sel[h].most_common(2))
            print(line)


if __name__ == "__main__":
    main()
