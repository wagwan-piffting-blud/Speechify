"""Reading the archive by VOTE, step 2: the tally.
Per recurring context and half-phone of its word, the units the plain decoder picked in each recording
(vote_decode.py). A unit WINS when it has at least MINV votes, from at least 3 different recordings, and at least
RATIO times the runner-up's votes. Every instance of the context then gets the winner as its label, also the
instances whose own read was something else. No winner (2.1.5 varies there, or nothing readable) = no label.
Checks printed (no answer key needed for the first; the second uses the run labeller's confirmed runs as truth):
   how often a winner is the unit a CONFIRMED run has at that half-phone (run_label2 + gap json anchors, ~98% right)
   how often it is the selector's first choice (it should often NOT be: that is the new information)
-> OUT_LABELS_DIR/<stem>.json (labels layout, kind "vote"), VOTE_DIR/winners.json {context: {half-phone: [unit, votes, runner-up, reads]}}
  python vote_tally.py VOTE_DIR FE_DIR OUT_LABELS_DIR [--gap GAP_DIR] [--picks PICKS.json] [--old-fe DIR] [--minv 5] [--ratio 3]
        [--share 0.5] [--edges]
        --share: the winner must also have that share of all reads of the half-phone    --edges: word edges may win too
        --old-fe: GAP_DIR / PICKS were made on that front-end output; clips whose sounds changed since are left out of the checks
        --split: a test set is kept out of OUT_LABELS_DIR: 15% of the recordings get no labels at all, and 10% of the contexts get
                 none in any clip; VOTE_DIR/test_key.json {stem: {half-phone: [winner, 1 if a held-out context, votes]}} for vote_score.py
  python vote_tally.py stems FE_DIR OUT.json     the clips of the test recordings ({stem: 1}, for guided_cands.py --stems-json)"""
import json
import sys
import zlib
from collections import Counter
from pathlib import Path

import numpy as np

from break_forms import parse


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def winners(votes, recs, minv, ratio, share=0.0, nh=None):
    """nh {context id: half-phones of its word}: given, only INNER half-phones can win (not the first two, not the
    last). A word is decoded on its own, and its edges come out wrong even with a clear winner (56-64% right against
    97.7% inside the word at a 60% share, measured on confirmed runs)."""
    out = {}
    for key, c in votes.items():
        if nh is not None and not 2 <= key[1] <= nh[key[0]] - 2:
            continue
        (u1, v1), v2 = c.most_common(1)[0], (c.most_common(2)[1][1] if len(c) > 1 else 0)
        tot = sum(c.values())
        if v1 >= minv and v1 >= ratio * v2 and v1 >= share * tot and len(recs[(key, u1)]) >= 3:
            out[key] = (u1, v1, v2, tot)
    return out


def main():
    if sys.argv[1] == "stems":
        stems = {f.stem: 1 for f in sorted(Path(sys.argv[2]).glob("*.fe")) if test_rec(f.stem)}
        Path(sys.argv[3]).write_text(json.dumps(stems))
        print(f"{len(stems)} clips of the test recordings -> {sys.argv[3]}")
        return
    vd, fe_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    minv, ratio = int(arg("--minv", 5)), float(arg("--ratio", 3))
    names = {i: k for k, i in json.loads((vd / "contexts.json").read_text()).items()}
    reads = {}
    votes, recs = {}, {}
    for f in sorted((vd / "reads").glob("*.npy")):
        try:
            r = np.load(f)
        except (ValueError, EOFError, OSError):
            continue
        if not len(r):
            continue
        reads[f.stem] = r
        rec = f.stem.rsplit("_", 1)[0]
        for c, p0, h, u, cf in r.tolist():
            if u >= 0:
                votes.setdefault((c, h), Counter())[u] += 1
                recs.setdefault(((c, h), u), set()).add(rec)
    n_rows = sum(len(r) for r in reads.values())
    n_reads = sum(int((r[:, 3] >= 0).sum()) for r in reads.values())
    print(f"{len(reads)} clips, {n_rows} half-phones in recurring contexts, {n_reads} of them decoded, {len({k[0] for k in votes})} contexts")
    gap_dir, pk_file = arg("--gap", ""), arg("--picks", "")
    picks = json.loads(Path(pk_file).read_text()) if pk_file else {}
    anchors = {}
    old_fe = arg("--old-fe", "")
    if old_fe:
        same = {s for s in reads if (Path(old_fe) / f"{s}.fe").exists()
                and [w[1] for w in parse(Path(old_fe) / f"{s}.fe")[0]] == [w[1] for w in parse(fe_dir / f"{s}.fe")[0]]}
        print(f"   {len(same)} of {len(reads)} clips have the same sounds as in {Path(old_fe).name}: confirmed runs and selector picks are checked on those only")
        picks = {s: v for s, v in picks.items() if s in same}
    if gap_dir:
        for f in Path(gap_dir).glob("*.json"):
            if f.stem in reads and (not old_fe or f.stem in same):
                anchors[f.stem] = {s0 + j: u0 + j for s0, u0, n in json.loads(f.read_text())["anchors"] for j in range(n)}
    n_all = 0
    for stem in reads:
        _, p = parse(fe_dir / f"{stem}.fe")
        n_all += 2 * p

    def report(win, label):
        lab = own = dec = in_a = ok_a = sel = sel_n = 0
        for stem, r in reads.items():
            a, pk = anchors.get(stem, {}), picks.get(stem, {})
            for c, p0, h, u, cf in r.tolist():
                w = win.get((c, h))
                if w is None:
                    continue
                lab += 1
                dec += u >= 0
                own += u == w[0]
                s = 2 * p0 + h
                if s in a:
                    in_a += 1
                    ok_a += a[s] == w[0]
                if str(s) in pk:
                    sel_n += 1
                    sel += pk[str(s)][0] == w[0]
        print(f"   {label}: {len(win)} winners -> {lab} labels = {100 * lab / max(n_all, 1):.1f}% of these clips' half-phones; a decoded instance's own read was the winner {100 * own / max(dec, 1):.1f}%; "
              f"in confirmed runs {in_a}: winner = the confirmed unit {100 * ok_a / max(in_a, 1):.1f}%; winner = the selector's first choice {100 * sel / max(sel_n, 1):.1f}%")

    share = float(arg("--share", 0.5))
    nh = None if "--edges" in sys.argv else {i: 2 * len(k.split("|")[3].split()) for i, k in names.items()}
    report(winners(votes, recs, 5, 3.0), "whole words, at least  5 votes, 3x the runner-up")
    for mv, sh in ((5, 0.0), (5, 0.4), (5, 0.5), (5, 0.6), (8, 0.5), (8, 0.6), (12, 0.6)):
        report(winners(votes, recs, mv, ratio, sh, nh), f"{'inner half-phones' if nh else 'whole words'}, at least {mv:2d} votes, {100 * sh:.0f}%+ of the reads")
    win = winners(votes, recs, minv, ratio, share, nh)
    tab = {}
    for (c, h), w in win.items():
        tab.setdefault(names[c], {})[str(h)] = list(w)
    # --winners-only FILE: just the winners table, to FILE (VOTE_DIR/winners.json and the labels stay as they are)
    if arg("--winners-only", ""):
        Path(arg("--winners-only", "")).write_text(json.dumps(tab, indent=0))
        print(f"{len(win)} winners ({minv} votes / {ratio:g}x / {100 * share:.0f}% share) -> {arg('--winners-only', '')}")
        return
    (vd / "winners.json").write_text(json.dumps(tab, indent=0))
    split = "--split" in sys.argv
    n_lab = n_clips = 0
    key = {}
    for stem, r in reads.items():
        _, p = parse(fe_dir / f"{stem}.fe")
        test = split and test_rec(stem)
        lab = {}
        for c, p0, h, u, cf in r.tolist():
            w = win.get((c, h))
            if w is None:
                continue
            unseen = split and test_ctx(names[c])
            if test:
                key.setdefault(stem, {})[str(2 * p0 + h)] = [w[0], int(unseen), w[1]]
            elif not unseen:
                lab[2 * p0 + h] = w[0]
        if test:
            continue
        n_lab += len(lab)
        n_clips += 1
        (out / f"{stem}.json").write_text(json.dumps({"n_slots": 2 * p, "labels": {str(s): u for s, u in sorted(lab.items())}, "kind": {str(s): "vote" for s in sorted(lab)}}))
    print(f"written with {minv} votes / {ratio:g}x / {100 * share:.0f}% share{'' if nh is None else ' / inner half-phones only'}: {n_lab} labels in {n_clips} clips -> {out}; winners table {vd / 'winners.json'}")
    if split:
        (vd / "test_key.json").write_text(json.dumps(key))
        n_key = sum(len(v) for v in key.values())
        n_un = sum(x[1] for v in key.values() for x in v.values())
        print(f"   held out: {len(key)} clips of the test recordings (no labels written for them) with {n_key} winner half-phones, {n_un} of them in "
              f"held-out contexts (those contexts have no label in any training clip) -> {vd / 'test_key.json'}")


def test_rec(stem):
    """15% of the recordings (all clips of a recording together)"""
    return zlib.crc32(stem.rsplit("_", 1)[0].encode()) % 100 < 15


def test_ctx(key):
    """10% of the contexts"""
    return zlib.crc32(key.encode()) % 100 < 10


if __name__ == "__main__":
    main()
