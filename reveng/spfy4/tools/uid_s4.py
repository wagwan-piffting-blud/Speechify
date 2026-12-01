"""THE S4 PROBE — did Speechify 4 pick a different unit than 3.0.5 did?

One file, chosen because it is the cleanest reference we have and its
provenance is already settled: `NWS_Warning` is PROVEN not to be our S3 engine
(40.2% unit agreement against a channel-matched ceiling of 92.5%,
[[reference_s4_refs_corpus]]). So a disagreement measured here is an engine
difference, not a channel artefact.

WHAT IS BEING ASKED, PRECISELY
------------------------------
For each half-phone slot, 3.0.5 gives us the pruned candidate pool and its
own pick. Score S4's audio for that slot against ONLY that pool. Then:

    S3's pick ranks 1  -> S4 plausibly chose the same unit
    S3's pick ranks N  -> S4 chose differently, and the winner names WHICH

⚠ THE HARD PART IS NOT SCORING, IT IS KNOWING WHERE TO CUT. On our own render
the engine reports the exact output offset of every slot (`SPFY_UID_DUMP`
`emit` records, 95.1% top-1). S4 emits no such record, so its slot positions
must be INFERRED, and every point of the result rides on that inference.

THE MAP, AND WHY IT IS NOT A GLOBAL RATE
----------------------------------------
Our render of this text is 49.34 s; S4's is 54.15 s; the ratio 1.0975 matches
the known `SPFY_RATE=0.911` for Melbourne exactly. But a single scale factor
assumes the extra time is spread evenly, and the engine has no duration
modification at all — unit durations come from the recordings, so a duration
difference must live in PAUSES and in which units were chosen. `--slope`
reports the local slope of the recovered map and settles that empirically
rather than assuming it.

So: DTW on CMVN-MFCC (CMVN because the two went through different channels),
giving a dense monotone map from our output time to S4's.

⚠ THE MAP IS NOT AN INDEPENDENT REFEREE. Where S4 chose the SAME unit the
frames match better and the path is more confident, so the map is mildly
biased TOWARD agreement. That is why the controls below are not optional: the
S4 number means nothing except as a drop from `ceiling-dtw-rate`, which runs
the identical pipeline over audio we know is ours.

THE CONTROLS (each strips one explanation from the S4 number)

    ceiling-exact      our render, engine-reported positions
                       -> the instrument's ceiling on this text
    ceiling-dtw        our render through S4's channel, DTW positions
                       -> prices the MAP and the CHANNEL
    ceiling-dtw-rate   same, plus stretched to S4's duration
                       -> prices the map, the channel AND a real rate
                          difference. THIS is what S4 must be read against.
    S4                 the reference itself

A drop from ceiling-dtw-rate to S4 is the only quantity here that is about
engines. Everything above it is instrument.

    python uid_s4.py --slope        # is S4 slower, or just pausier?
    python uid_s4.py --null
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import features                                             # noqa: E402
from spfy4m import core                                     # noqa: E402
from vdb_uid import UidResolver                             # noqa: E402
from uid_gate import VIN, VDB, VCF, EXE, SR                 # noqa: E402
from uid_closed import (WORKERS, build_rows, dump_records,   # noqa: E402
                        audio_cache, measure, rank_matrix, top1_hits,
                        probe_of, rank_of, trim_of)

REF_DIR = Path(r"/home/wags/ctmp/extra_refs")
STEM = "NWS_Warning"
HOP_MS = features.FRAME_PERIOD_MS      # 5 ms; the DTW band is in these units


def s4_channel(src_wav, dst_wav):
    """The channel NWS_Warning went through: 44.1 kHz stereo 128 kbps MP3,
    then down to 8 kHz mono. Measured to cost essentially nothing for unit
    agreement (92.1% -> 92.5%), which is what makes this control honest --
    it isolates the MAP, not the codec ([[reference_s4_refs_corpus]])."""
    mp3 = Path(str(dst_wav) + ".mp3")
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(src_wav),
                    "-ac", "2", "-ar", "44100", "-b:a", "128k", str(mp3)],
                   check=False)
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3),
                    "-ac", "1", "-ar", str(SR), str(dst_wav)], check=False)
    return dst_wav


def render(text, out_wav, dump=None, rate=None):
    env = dict(os.environ)
    if dump:
        env["SPFY_UID_DUMP"] = str(dump)
    if rate:
        env["SPFY_RATE"] = str(rate)
    subprocess.run([str(EXE), str(VIN), str(VDB), str(VCF), text,
                    str(out_wav)], capture_output=True, text=True,
                   env=env, check=False)
    return out_wav


def feats(x):
    """CMVN-MFCC frames, (n, dims). CMVN is doing real work here: our render
    and the reference went through different channels, and a fixed filter is
    additive in the cepstral domain."""
    m = features.mfcc(np.asarray(x, np.float64), SR).T
    return (m - m.mean(0)) / (m.std(0) + 1e-8)


def sample_map(x_src, x_dst, band_ms=1000):
    """-> f(sample in x_src) = sample in x_dst, via DTW on CMVN-MFCC."""
    fa, fb = feats(x_src), feats(x_dst)
    band = int(round(band_ms / HOP_MS))
    mp = core.dtw_map(fa, fb, band=band)
    hop = int(round(SR * HOP_MS / 1000.0))

    def f(pos):
        i = int(np.clip(pos // hop, 0, len(mp) - 1))
        return int(mp[i] * hop)
    return f, mp


def remap_rows(rows, f, scale_nom=True):
    """Copy `rows` with the slot's SPAN moved into the target's time base.

    ⚠ THIS ONCE RESCALED `out` BUT NOT `nom`, AND THAT SILENTLY RIGGED THE
    ANSWER. The reasoning was that the engine never modifies duration, so a
    unit is the same length in both renders. True for a unit -- but the
    question here is which unit, and if S4 chose a LONGER one then the audio
    occupying that slot really is longer.

    The consequence was not a small bias. The scorer drops any candidate
    longer than the probe (`len(probe) < len(a)`), so a probe sized from OUR
    unit could not admit a longer rival at all: the recovered set was
    restricted to units no longer than ours, in flat contradiction of the
    independent finding that S4's speech runs 1.081x longer. It showed up as a
    substituted render getting SHORTER (44.89 s) while S4 is LONGER (54.15 s),
    and as the pad sweep steadily improving S4 from 38% to 48% -- widening the
    window was quietly re-admitting the excluded candidates.

    So map BOTH ends of the span and let the target's own timing set the
    length. `scale_nom=False` restores the old behaviour for comparison.
    """
    out = []
    for r in rows:
        q = dict(r)
        a = f(r["out"])
        q["out"] = a
        if scale_nom:
            b = f(r["out"] + r["nom"])
            q["nom"] = max(int(b - a), 64)
        out.append(q)
    return out


def score_all(x, rows, res, cache, pad, mode):
    """Full per-slot result: winner, S3's rank and both NCCs.

    Threaded because it is the same correlation load as `measure`, and this
    box has 24 of them ([[feedback_saturate_the_machine]]).
    """
    from concurrent.futures import ThreadPoolExecutor
    from uid_closed import score_pool

    def one(r):
        scored = score_pool(x, r, cache, pad, mode)
        if len(scored) < 2:
            return None
        order = [u for u, _v in scored]
        rank = order.index(r["uid"]) + 1 if r["uid"] in order else -1
        sp_w, sp_s = res.span(scored[0][0]), res.span(r["uid"])
        return {"slot": r["key"][1], "phrase": r["key"][0], "out": r["out"],
                "pool_uids": order, "s3_uid": r["uid"], "s3_rank": rank,
                "s3_ncc": dict(scored).get(r["uid"], float("nan")),
                "winner": scored[0][0], "win_ncc": scored[0][1],
                "win_len": sp_w[1] if sp_w else 0,
                "s3_len": sp_s[1] if sp_s else 0,
                "pool": len(scored)}

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        return [d for d in ex.map(one, rows) if d]


def profile(res_rows, n_dec=10):
    """⚠ IS THE DISAGREEMENT REAL, OR IS PART OF THE UTTERANCE MISALIGNED?

    A DTW path is pinned at both ends, and the step pattern limits how fast it
    can absorb a leading-silence difference, so the OPENING is the most likely
    place for the map to be wrong. A uniform top-1 across the utterance is
    evidence of genuine disagreement; a hole at one end is an instrument
    defect wearing the same number.

    Also splits the LOSING slots by the winner's NCC. A winner at 0.95 is not
    'some other candidate scored higher' -- it is a near-exact match to the
    audio, i.e. a claim that we have literally recovered the unit S4 used. A
    winner at 0.4 is just noise winning a weak field.
    """
    if not res_rows:
        return
    xs = np.array([d["out"] for d in res_rows], dtype=float)
    hit = np.array([d["s3_rank"] == 1 for d in res_rows])
    lo, hi = xs.min(), xs.max() + 1
    print("\n  TOP-1 BY POSITION IN THE UTTERANCE "
          "(flat = real disagreement; a hole = a map defect)")
    line = "   "
    for k in range(n_dec):
        m = (xs >= lo + (hi - lo) * k / n_dec) & \
            (xs < lo + (hi - lo) * (k + 1) / n_dec)
        line += (f" {np.mean(hit[m]):5.0%}" if m.sum() else "     -")
    print(line + f"    (deciles, n={len(res_rows)})")

    lost = [d for d in res_rows if d["s3_rank"] != 1]
    if not lost:
        return
    wn = np.array([d["win_ncc"] for d in lost])
    sn = np.array([d["s3_ncc"] for d in lost], dtype=float)
    strong = wn >= 0.80
    print(f"\n  OF THE {len(lost)} SLOTS S3'S PICK LOST:")
    print(f"    winner NCC >= 0.80: {int(strong.sum())} "
          f"({strong.mean():.0%})   NOT proof on its own -- see below")
    print(f"    median winner NCC {np.median(wn):.3f} vs "
          f"S3's pick {np.nanmedian(sn):.3f}  "
          f"(gap {np.median(wn) - np.nanmedian(sn):+.3f})")
    print("    The GAP is the robust part: it says S3's unit is not in the")
    print("    audio. WHICH unit replaced it is a weaker, separate claim.")

    # ⚠ THE DURATION AUDIT. The scorer once gave short candidates more shift
    # positions than long ones, so the "recovered" set came out systematically
    # SHORT -- against an independent finding that S4's speech runs 1.081x
    # LONGER. That bias is invisible in a top-1 number and obvious here, so it
    # is printed every run whether or not anyone asks.
    wl = np.array([d["win_len"] for d in lost], dtype=float)
    sl = np.array([d["s3_len"] for d in lost], dtype=float)
    ok = (wl > 0) & (sl > 0)
    if ok.sum():
        print(f"\n  DURATION AUDIT over the losing slots: winner / S3 pick "
              f"length = {np.median(wl[ok] / sl[ok]):.3f} (median)")
        print(f"    S4's speech is 1.081x ours, so a ratio well BELOW 1.0 "
              f"means the scorer still favours short units.")
    run_evidence(res_rows)


def run_evidence(res_rows):
    """⚠ THE TEST THAT SEPARATES 'A RIVAL SCORED HIGHER' FROM 'THIS IS THE
    UNIT S4 USED'.

    A high winner NCC proves less than it looks: pool members were
    PRESELECTED to be acoustically similar, and the VDB is known to hold
    near-duplicate audio in different recordings
    ([[reference_uid_recovery_gate]]). In the control -- audio we KNOW is ours
    -- most losing slots ALSO have a winner above 0.80. So that threshold
    cannot distinguish a recovered unit from a lucky twin.

    This can. The engine emits runs of CONSECUTIVE uids (uid, uid+1, ...) --
    that is the concatenator's own batching rule, and it is why our picks form
    long +1 chains. Noise has no reason to. So:

        winners chain as uid+1 across adjacent slots  -> a real selection
        winners are unrelated slot to slot            -> rivals winning singly

    Reported beside S3's own chain rate, which is the shape a genuine engine
    trace produces on this same text.
    """
    by = sorted(res_rows, key=lambda d: (d["phrase"], d["slot"]))
    pairs = w_chain = s_chain = 0
    lost_pairs = []
    for a, b in zip(by, by[1:]):
        if b["phrase"] != a["phrase"] or b["slot"] != a["slot"] + 1:
            continue
        pairs += 1
        if b["winner"] == a["winner"] + 1:
            w_chain += 1
        if b["s3_uid"] == a["s3_uid"] + 1:
            s_chain += 1
        if a["s3_rank"] != 1 and b["s3_rank"] != 1:
            lost_pairs.append((a, b))
    if not pairs:
        return
    print(f"\n  CONSECUTIVE-UID CHAINING over {pairs} adjacent slot pairs:")
    print(f"    winners chain (uid+1): {w_chain/pairs:6.1%}")
    print(f"    S3's own picks chain : {s_chain/pairs:6.1%}   "
          f"<- what a real engine trace looks like")

    # ⚠ THE FIGURE ABOVE IS CONTAMINATED where the pick WON: there the winner
    # IS S3's pick, so it inherits S3's chaining for free. The only pairs that
    # test anything are those where BOTH slots rejected S3's unit.
    if len(lost_pairs) < 8:
        print(f"    (only {len(lost_pairs)} both-lost pairs -- too few to "
              f"judge the winners)")
        return
    hit = sum(1 for a, b in lost_pairs if b["winner"] == a["winner"] + 1)
    # Chance: the winners are drawn from the pools we actually searched, so
    # the baseline must be too. Picking uniformly from each pool preserves
    # pool SIZE and CONTENT and destroys only the choice.
    rng = np.random.default_rng(3)
    null = []
    for _ in range(2000):
        c = 0
        for a, b in lost_pairs:
            ua = int(rng.choice(a["pool_uids"]))
            ub = int(rng.choice(b["pool_uids"]))
            if ub == ua + 1:
                c += 1
        null.append(c / len(lost_pairs))
    null = np.asarray(null)
    p = float(np.mean(null >= hit / len(lost_pairs)))
    print(f"\n    RESTRICTED to the {len(lost_pairs)} pairs where BOTH slots "
          f"rejected S3's unit:")
    print(f"      winners chain: {hit/len(lost_pairs):6.1%}   "
          f"random pool draw: {null.mean():6.1%} "
          f"(99th pct {np.percentile(null, 99):.1%})   p={p:.4f}")
    print("      Chaining well above the pool baseline means the winners are")
    print("      a COHERENT RUN, i.e. a real selection -- not similar-sounding")
    print("      rivals each winning their own slot by luck.")


def losers(res_rows, limit=15):
    """The deliverable: named alternatives, strongest claims first."""
    lost = [d for d in res_rows if d["s3_rank"] != 1]
    lost.sort(key=lambda d: -d["win_ncc"])
    return lost[:limit]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=250)
    ap.add_argument("--pad", type=int, default=80)
    ap.add_argument("--mode", default="core", choices=("span", "core"))
    ap.add_argument("--rate", type=float, default=None,
                    help="stretch for the rate control; default = measured")
    ap.add_argument("--slope", action="store_true",
                    help="is S4 uniformly slower, or the same rate with "
                         "longer pauses?")
    ap.add_argument("--pad-sweep", action="store_true",
                    help="rule out a mis-sized probe window")
    ap.add_argument("--null", action="store_true")
    ap.add_argument("--perm", type=int, default=5000)
    ap.add_argument("--json", default=None,
                    help="write per-slot results (S4 + control) here")
    ap.add_argument("--profile", action="store_true",
                    help="is the disagreement uniform, or a map defect?")
    ap.add_argument("--losers", action="store_true",
                    help="name the candidate that beat S3's pick")
    a = ap.parse_args()

    text = (REF_DIR / f"{STEM}.crs.txt").read_text(encoding="utf-8").strip()
    ref_wav = REF_DIR / f"{STEM}.wav"
    print(f"{WORKERS} workers   text {len(text.split())} words   "
          f"ref {ref_wav.name}")

    tmp = Path(tempfile.mkdtemp(prefix="uids4_"))
    jl = tmp / "uid.jsonl"
    clean = render(text, tmp / "s3.wav", dump=jl)
    x_clean, _ = core.load_audio(clean, sr=SR)
    x_s4, _ = core.load_audio(ref_wav, sr=SR)
    dur_ours, dur_s4 = len(x_clean) / SR, len(x_s4) / SR
    ratio = dur_s4 / dur_ours
    rate = a.rate if a.rate else round(1.0 / ratio, 3)
    print(f"ours {dur_ours:.2f}s   S4 {dur_s4:.2f}s   "
          f"ratio {ratio:.4f}   => SPFY_RATE {rate}")

    cands, picks, emits = dump_records(text, tmp / "s3b.wav", tmp / "b.jsonl")
    res = UidResolver(VIN, VDB)
    rows, forced, anchor = build_rows(cands, picks, emits, res, a.limit)
    print(f"{len(rows)} decidable slots  "
          f"(dropped: {forced} forced/no-pool, {anchor} anchor-expanded)")
    cache = audio_cache(res, rows)
    print(f"{len(cache)} distinct candidate units decoded")

    # ---- the map, and what it says about WHY S4 is longer ----------------
    print("\nbuilding DTW maps (CMVN-MFCC, 5 ms hop)...")
    f_s4, mp_s4 = sample_map(x_clean, x_s4)
    if a.slope:
        sl = core.dtw_slope(mp_s4, win=100)
        lo, hi = int(0.05 * len(sl)), int(0.95 * len(sl))
        s = sl[lo:hi]
        print(f"\nLOCAL SLOPE of the S3->S4 map (1.0 = same rate)")
        print(f"  median {np.median(s):.3f}   p10 {np.percentile(s, 10):.3f} "
              f" p90 {np.percentile(s, 90):.3f}  p99 "
              f"{np.percentile(s, 99):.3f}")
        print(f"  overall duration ratio is {ratio:.3f}")
        if abs(np.median(s) - ratio) < 0.03:
            print("  -> UNIFORMLY slower: the whole utterance is stretched.")
        elif np.median(s) < ratio - 0.03:
            print("  -> NOT uniform. Speech runs closer to our own rate and")
            print("     the extra time is concentrated -- i.e. PAUSES and")
            print("     unit choice, not a time-scale. This is what the")
            print("     engine's no-duration-modification design predicts.")

    # ---- conditions -------------------------------------------------------
    ch = s4_channel(clean, tmp / "chan.wav")
    x_ch, _ = core.load_audio(ch, sr=SR)
    f_ch, _ = sample_map(x_clean, x_ch)

    stretched = render(text, tmp / "s3_rate.wav", rate=rate)
    x_rt_raw, _ = core.load_audio(stretched, sr=SR)
    ch2 = s4_channel(stretched, tmp / "chan2.wav")
    x_rt, _ = core.load_audio(ch2, sr=SR)
    f_rt, _ = sample_map(x_clean, x_rt)
    print(f"rate control: {len(x_rt_raw)/SR:.2f}s (target {dur_s4:.2f}s)")

    print("\nCLOSED-SET TOP-1 — S3's pick against its own pool")
    measure(x_clean, rows, res, cache, a.pad, a.mode,
            "ceiling-exact (engine positions)")
    measure(x_ch, remap_rows(rows, f_ch), res, cache, a.pad, a.mode,
            "ceiling-dtw (map + channel)")
    rows_rt = remap_rows(rows, f_rt)
    measure(x_rt, rows_rt, res, cache, a.pad, a.mode,
            "ceiling-dtw-rate  <- READ S4 VS THIS")
    rows_s4 = remap_rows(rows, f_s4)
    s4_top1, _m, _c, n4 = measure(x_s4, rows_s4, res, cache, a.pad, a.mode,
                                  "S4 (NWS_Warning)  MEASURED")
    # The old span rule, kept as a visible control rather than deleted: it is
    # the difference between "which unit" and "which unit no longer than ours".
    measure(x_s4, remap_rows(rows, f_s4, scale_nom=False), res, cache,
            a.pad, a.mode, "S4, span NOT rescaled (biased short)")

    if a.pad_sweep:
        # ⚠ THE OBVIOUS ALTERNATIVE EXPLANATION for a low S4 number: the
        # probe window is simply mis-sized. `nom` is not rescaled by the
        # map, so if S4's span for a slot really is ~10% longer the window
        # could be clipping it. If that were the cause, widening the pad
        # would recover the rate control AND S4 together. If instead S4
        # stays flat while the control moves, the window is not the story.
        print("\nWINDOW SENSITIVITY (does a wider probe rescue S4?)")
        print(f"  {'pad':>6s}  {'ceil-dtw-rate':>14s}  {'S4':>8s}")
        for pad in (40, 80, 160, 320, 640):
            c, _m, _c, _n = measure(x_rt, rows_rt, res, cache, pad, a.mode)
            s, _m, _c2, _n = measure(x_s4, rows_s4, res, cache, pad, a.mode)
            print(f"  {pad:6d}  {c:13.1%}  {s:7.1%}")

    if a.null:
        print(f"\nPERMUTATION NULL on S4 ({a.perm} shuffles)")
        R = rank_matrix(x_s4, rows_s4, res, cache, a.pad, a.mode)
        r = core.matched_rate_null(top1_hits(R), a.perm)
        print(f"  real top-1        {r['real']:6.1%}   (n={r['n']})")
        print(f"  shuffled pairing  {r['null_mean']:6.1%}  "
              f"99th pct {r['null_hi']:6.1%}")
        print(f"  p = {r['p']:.4f}")
        print("  p low  => the slots really are located; a low top-1 is then")
        print("            evidence S4 CHOSE DIFFERENTLY.")
        print("  p high => the map failed and the top-1 says nothing.")

    if a.losers or a.profile:
        det = score_all(x_s4, rows_s4, res, cache, a.pad, a.mode)
        ctl = score_all(x_rt, rows_rt, res, cache, a.pad, a.mode)
        if a.profile:
            print("\nS4 " + "-" * 60)
            profile(det)
            print("\nCONTROL (ceiling-dtw-rate) " + "-" * 44)
            print("  The same breakdown on audio we KNOW is ours. Any shape "
                  "the\n  two share is the instrument, not S4.")
            profile(ctl)
        if a.json:
            out = Path(a.json)
            out.write_text(json.dumps(
                {"stem": STEM, "text_words": len(text.split()),
                 "dur_ours": dur_ours, "dur_s4": dur_s4, "ratio": ratio,
                 "pad": a.pad, "mode": a.mode,
                 "s4": [{k: (float(v) if isinstance(v, (np.floating,))
                             else v)
                         for k, v in d.items() if k != "pool_uids"}
                        for d in det],
                 "control": [{k: (float(v) if isinstance(v, (np.floating,))
                                  else v)
                              for k, v in d.items() if k != "pool_uids"}
                             for d in ctl]}, indent=1), encoding="utf-8")
            print(f"\nwrote {out}  ({len(det)} S4 slots, {len(ctl)} control)")
        if a.losers:
            print("\nSLOTS WHERE S3'S PICK LOST — strongest claims first")
            for d in losers(det):
                print(f"  phrase {d['phrase']} slot {d['slot']:3d}: "
                      f"S3 picked {d['s3_uid']:6d} (rank {d['s3_rank']:2d}/"
                      f"{d['pool']:3d}, ncc {d['s3_ncc']:.3f})  "
                      f"beaten by {d['winner']:6d} "
                      f"(ncc {d['win_ncc']:.3f})")
            print("  Each line is a testable claim: pull both units with "
                  "vdb_uid and listen.")

    print(f"\n  n={n4} slots scored on S4, top-1 {s4_top1:.1%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
