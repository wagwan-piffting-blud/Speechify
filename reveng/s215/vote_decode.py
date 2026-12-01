"""Reading the archive by VOTE, step 1: every instance of a recurring word context decoded on its own.
A context = a word as the front end writes it (its sounds included) with the word before and the word after ("^" /
"$" at a pause). One off-air recording is too noisy to say which unit a short word is; the same context in many
recordings is put to a vote (vote_tally.py): wrong reads scatter over dozens of units, the unit 2.1.5 played is
picked again and again ("for" after "warning": 30 votes against 2).
Here: for each clip, each word whose context occurs in at least --min recordings is decoded by the plain decoder
over the word's stretch of audio (its aligner times), with ALL inventory units of its sounds. The selector is not
asked: the picks are the audio's own.
-> OUT_DIR/contexts.json {key: id} (key = "prev|word|next|sounds"), OUT_DIR/reads/<stem>.npy rows
   [context id, index of the word's first sound in the clip, half-phone in the word, unit, confidence x 1000]
   (unit -1: an instance left undecoded because its context already has --cap decoded ones, OUT_DIR/plan.json)
  MTCUF_DATA=... MTCUF_WAYBACK=CLIPS MTCUF_MODE=frame [RUN_SHIFT_MS=-36] python vote_decode.py FE_DIR OUT_DIR [--min 8] [--shard I/N]
        [--reuse OLD_OUT_DIR,OLD_FE_DIR,OLD_CLIPS]   words an earlier run (on other text) already read are not decoded again
        [--margin]   decode each word with one sound of the neighbour on each side it runs into (rows for the word only)"""
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf/tools")
import wb_dense as WD  # noqa: E402
import wb_tile as W  # noqa: E402
from wb_tile import M  # noqa: E402

from run_verify import arg  # noqa: E402
from vote_alts import widen  # noqa: E402

SHIFT = float(os.environ.get("RUN_SHIFT_MS", 0)) / 1000.0


def keys_of(fw):
    """per front-end word: "prev|word|next|sounds" ("^" / "$" where a pause separates them)"""
    out = []
    for i, (w, ph, pause, _) in enumerate(fw):
        prev = "^" if i == 0 or pause else fw[i - 1][0]
        nxt = "$" if i + 1 == len(fw) or fw[i + 1][2] else fw[i + 1][0]
        out.append(f"{prev}|{w}|{nxt}|{' '.join(ph)}")
    return out


def contexts(fe_dir, out, mn, cap):
    """-> {key: id}, {stem: [front-end word indices to decode]} (None: all). A context needs about 30 reads for its
    vote, not hundreds: at most `cap` instances are decoded, taken evenly over its recordings; the others get the
    winner as their label all the same (rows with unit -1)."""
    f, g = out / "contexts.json", out / "plan.json"
    if f.exists():
        return json.loads(f.read_text()), (json.loads(g.read_text()) if g.exists() else None)
    inst = {}
    for p in sorted(fe_dir.glob("*.fe")):
        fw, _ = WD.fe_words(p)
        rec = p.stem.rsplit("_", 1)[0]
        for i, (k, (w, ph, _, _)) in enumerate(zip(keys_of(fw), fw)):
            if w and ph:
                inst.setdefault(k, {}).setdefault(rec, []).append((p.stem, i))
    keep = {k: i for i, k in enumerate(sorted(k for k, v in inst.items() if len(v) >= mn))}
    plan, n_all, n_dec = {}, 0, 0
    for k in keep:
        lists = [inst[k][r] for r in sorted(inst[k])]
        n_all += sum(len(v) for v in lists)
        take, depth = [], 0
        while len(take) < cap and any(depth < len(v) for v in lists):
            take += [v[depth] for v in lists if depth < len(v)]
            depth += 1
        for stem, i in take[:cap]:
            plan.setdefault(stem, []).append(i)
        n_dec += min(len(take), cap)
    print(f"{n_all} words in recurring contexts, {n_dec} to decode (at most {cap} per context)", flush=True)
    g.write_text(json.dumps(plan))
    f.write_text(json.dumps(keep))
    return keep, plan


def old_reads(stem, reuse):
    """{(start ms, end ms, sounds): [(half-phone, unit, conf)]} of an earlier run on other text: a word with the same
    sounds over the same stretch of audio decodes the same, whatever its context is now"""
    if not reuse:
        return {}
    vote, fe_dir, fa_dir = (Path(p) for p in reuse.split(","))
    try:
        r = np.load(vote / "reads" / f"{stem}.npy")
        fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
        keep, W.WAYBACK = W.WAYBACK, fa_dir
        try:
            words, _ = W.tg_tiers(stem)
        finally:
            W.WAYBACK = keep
    except (OSError, ValueError, EOFError):
        return {}
    by_p0 = {}
    for _, p0, h, u, cf in r.tolist():
        by_p0.setdefault(p0, []).append((h, u, cf))
    out = {}
    for ch in WD.chunks(fw, words):
        for i, j in ch:
            _, ph, _, p0 = fw[i]
            if p0 in by_p0 and len(by_p0[p0]) == 2 * len(ph):
                out[(round(1000 * words[j][1]), round(1000 * words[j][2]), " ".join(ph))] = by_p0[p0]
    return out


def main():
    fe_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
    (out / "reads").mkdir(parents=True, exist_ok=True)
    mn = int(arg("--min", 8))
    reuse = arg("--reuse", "")
    margin = "--margin" in sys.argv
    # --alts: units of neighbouring sounds are candidates too (vote_alts.py); do not combine with --reuse of a run without it
    alts = "--alts" in sys.argv
    # the decoder keeps TOPN units per half-phone by their own first-pass score, plus the successors of the units kept
    # just before: a unit INSIDE a run gets in as a successor, a unit that STARTS one has to make the top by itself
    W.TOPN = int(arg("--topn", W.TOPN))
    si, sn = (int(v) for v in arg("--shard", "0/1").split("/"))
    ctx, plan = contexts(fe_dir, out, mn, int(arg("--cap", 48)))
    print(f"{len(ctx)} contexts heard in {mn}+ recordings", flush=True)
    stems = sorted(p.stem for p in fe_dir.glob("*.fe") if (W.WAYBACK / f"{p.stem}.TextGrid").exists() and (W.WAYBACK / f"{p.stem}.wav").exists())
    M.lib()
    M.set_threads(4)
    for k, stem in enumerate(stems):
        dst = out / "reads" / f"{stem}.npy"
        if k % sn != si or dst.exists():
            continue
        t0 = time.time()
        fw, _ = WD.fe_words(fe_dir / f"{stem}.fe")
        try:
            words, _ = W.tg_tiers(stem)
        except OSError:
            continue
        keys = keys_of(fw)
        all_pairs = [(i, j) for ch in WD.chunks(fw, words) for i, j in ch]
        pair_set = set(all_pairs)
        pairs = [(i, j) for i, j in all_pairs if keys[i] in ctx]
        rows = []
        n_old = 0
        if pairs:
            old = old_reads(stem, reuse)
            todo = None if plan is None else set(plan.get(stem, []))
            obs = None
            for i, j in pairs:
                _, ph, _, p0 = fw[i]
                hit = old.get((round(1000 * words[j][1]), round(1000 * words[j][2]), " ".join(ph)))
                if hit and hit[0][1] >= 0:
                    rows += [(ctx[keys[i]], p0, h, u, cf) for h, u, cf in hit]
                    n_old += 1
                    continue
                if todo is not None and i not in todo:
                    rows += [(ctx[keys[i]], p0, h, -1, 0) for h in range(2 * len(ph))]
                    continue
                if obs is None:
                    x, _ = sf.read(W.WAYBACK / f"{stem}.wav", dtype="float32")
                    obs = M.bandpass(x if x.ndim == 1 else x.mean(axis=1))
                a, b = words[j][1] + SHIFT, words[j][2] + SHIFT
                if b - a < 0.03 or a < 0.06 or b * 8000 + 4000 > len(obs):
                    continue
                labels, starts = WD.word_positions(ph, a, b, [])
                if alts:
                    labels = widen(ph, labels, W.LABS)
                lead = 0
                if margin:
                    # one sound of each neighbour the word runs into: the word's edge half-phones then have their
                    # joins on both sides (decoded alone, an edge is pulled into the word's own inner run)
                    if (i - 1, j - 1) in pair_set and not fw[i][2] and words[j][1] - words[j - 1][2] < 0.06 and fw[i - 1][1]:
                        pl, ps = WD.word_positions(fw[i - 1][1], words[j - 1][1] + SHIFT, words[j - 1][2] + SHIFT, [])
                        labels, starts, lead = pl[-2:] + labels, ps[-2:] + starts, 2
                    if (i + 1, j + 1) in pair_set and not fw[i + 1][2] and words[j + 1][1] - words[j][2] < 0.06 and fw[i + 1][1]:
                        nl, ns = WD.word_positions(fw[i + 1][1], words[j + 1][1] + SHIFT, words[j + 1][2] + SHIFT, [])
                        if ns[1] * 1.0 + 4000 < len(obs):
                            labels, starts = labels + nl[:2], starts + ns[:2]
                try:
                    r = W.decode_obs(obs, labels, np.asarray(starts, np.int64), [0] * len(labels))
                except RuntimeError:
                    r = None
                if r is None:
                    continue
                rows += [(ctx[keys[i]], p0, h, int(p["unit"]), int(round(1000 * float(p["conf"])))) for h, p in enumerate(r["positions"][lead:lead + 2 * len(ph)])]
        np.save(dst, np.array(rows, np.int64).reshape(-1, 5))
        print(f"{stem}: {len(pairs)} words in recurring contexts ({n_old} taken from the earlier run), {len(rows)} half-phones read, {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
