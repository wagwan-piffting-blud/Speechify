#!/usr/bin/env python3
"""Recover a misaligned recording by cropping the AUDIO to the text, not by
throwing the recording away.

`vb_extentcheck` finds recordings whose transcript describes a different part
of the file than the aligner put it on -- typically a Wayback chunk holding
four CRS products paired with the text of one. Dropping them costs 18,866 units
(5.7% of the inventory). Cropping costs nothing but a re-align.

WHERE THE CROP COMES FROM. The cached Whisper pass over the same audio gives an
independent time base. Anchor words common to the .lab and the ASR give a
residual `tier_t - asr_t`; the product therefore begins at `tier_start - r_head`
and ends at `tier_end - r_tail`, where the two r's are medians over the first
and last few anchors rather than over the file (the failing files are exactly
the ones whose residual is NOT constant).

⚠ THE EDGES ARE SNAPPED INTO SILENCE, NEVER INTO SPEECH. MFA cannot skip audio:
anything left inside the crop must be accounted for by some word, so a crop
ending mid-sentence hands the neighbouring product's syllables to the last word
of ours. The boundary is walked outward to the nearest silence run and refuses
to move more than --snap seconds.

⚠ THE ORIGINAL CORPUS IS NEVER TOUCHED. A new corpus directory is built with
hard links for the untouched recordings and real files for the cropped ones, so
the current voice keeps building from exactly what it built from before and the
two can be compared.

⚠ A CROP IS A HYPOTHESIS UNTIL IT IS RE-MEASURED. `--verify` runs the same
coverage and offset instrument over the re-aligned result and prints before and
after per recording. Anything that did not improve should be excluded, not
kept: this tool can make a file worse.

    python vb_recrop.py                 # plan only, writes nothing
    python vb_recrop.py --write
    python vb_recrop.py --verify
"""
import argparse
import json
import os
import shutil
import sys
import wave
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_extentcheck as EX  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

OUT = REPO / "reveng" / "en-US" / "donnart" / "output"
SRC_AUDIO = OUT / "audio"
SRC_TG = OUT / "audio_tg"
DST_AUDIO = OUT / "audio_crop"
DST_TG = OUT / "audio_crop_tg"
PLAN = DATA / "vb_recrop.json"

SIDECARS = (".txt", ".lab", ".fe", ".sp")   # text-derived: crop does not alter
DERIVED = (".f0",)                          # audio-derived: must be redone


def flagged(cover_max, off_max, spread_max):
    ext = {r["stem"]: r for r in json.loads(
        (DATA / "vb_extent.json").read_text(encoding="utf-8"))["rows"]}
    dri = {r["stem"]: r for r in json.loads(
        (DATA / "vb_drift.json").read_text(encoding="utf-8"))["rows"]
        if "spread_s" in r}
    out = {}
    for stem, e in ext.items():
        d = dri.get(stem)
        why = []
        if e["cover"] < cover_max:
            why.append(f"cover {e['cover']:.2f}")
        if d and abs(d["median_dt"]) > off_max:
            why.append(f"offset {d['median_dt']:+.0f}s")
        if d and d["spread_s"] > spread_max:
            why.append(f"spread {d['spread_s']:.0f}s")
        if why:
            out[stem] = {"why": why, "ext": e, "dri": d}
    return out


def silence_runs(stem):
    mask, fdur, dur = EX.speech_mask(SRC_AUDIO / f"{stem}.wav")
    return mask, fdur, dur


def snap_out(mask, fdur, t, direction, limit):
    """Walk `t` outward until it is inside silence, at most `limit` seconds."""
    i = int(round(t / fdur))
    steps = int(limit / fdur)
    for k in range(steps + 1):
        j = i + direction * k
        if j < 0 or j >= mask.size:
            return max(0.0, min(t + direction * k * fdur, mask.size * fdur))
        if not mask[j]:
            return j * fdur
    return t + direction * limit


def word_rate():
    """Words per second of ALIGNED SPEECH, from the recordings that pass.

    ⚠ THIS IS THE CONSTRAINT THE FIRST ATTEMPT LACKED. A crop is not free to be
    any length: the text has to fit in it at the rate she actually talks.
    NYCCWFNYC was cropped to 70.8s for 245 words -- 3.5 w/s, half again her
    fastest -- and MFA simply refused to align it. Measured here rather than
    assumed, because per-office rate spans 1.8x across this corpus.
    """
    ext = {r["stem"]: r for r in json.loads(
        (DATA / "vb_extent.json").read_text(encoding="utf-8"))["rows"]}
    dri = {r["stem"]: r for r in json.loads(
        (DATA / "vb_drift.json").read_text(encoding="utf-8"))["rows"]
        if "spread_s" in r}
    rates = []
    for stem, e in ext.items():
        d = dri.get(stem)
        if not d or e["cover"] < 0.99 or abs(d["median_dt"]) > 1.0 \
                or d["spread_s"] > 1.5:
            continue
        lab = EX.AUDIO / f"{stem}.lab"
        if not lab.is_file() or e["tier_s"] <= 0:
            continue
        n = len(EX._W.findall(lab.read_text(encoding="utf-8",
                                            errors="replace").lower()))
        rates.append(n / e["tier_s"])
    r = np.array(rates)
    return float(np.median(r)), float(np.percentile(r, 5)), \
        float(np.percentile(r, 95)), len(r)


def search_window(stem, dur_s, mask, fdur, dur, step=0.5):
    """Slide a window of the required length and keep the best content match.

    Independent of the residual: it asks only "where in this audio does the ASR
    say roughly what the .lab says, over a stretch long enough to hold it".
    Returns (start, score) with score the fraction of the .lab's content words
    found inside the window.
    """
    office, ts, pil = stem.split("_", 2)
    ww, _ = EX.whisper_words(office, ts, pil)
    lab = EX._W.findall((SRC_AUDIO / f"{stem}.lab")
                        .read_text(encoding="utf-8", errors="replace").lower())
    want = [w for w in lab if len(w) >= 4 and w not in EX._STOP]
    if not ww or len(want) < 5:
        return None, 0.0
    from collections import Counter
    need = Counter(want)
    best, best_s = -1.0, 0.0
    s = 0.0
    while s + dur_s <= dur + step:
        got = Counter(w for w, t in ww
                      if len(w) >= 4 and w not in EX._STOP and s <= t < s + dur_s)
        hit = sum(min(v, got[k]) for k, v in need.items())
        sc = hit / len(want)
        if sc > best:
            best, best_s = sc, s
        s += step
    return best_s, round(best, 3)


def plan_one(stem, snap, wps, headroom=1.15):
    """Locate the text in the audio by SEARCH, under a rate constraint.

    The first version derived the span from the alignment residual, which is
    circular -- the residual comes from the alignment being repaired. It put
    245 words into 70.8s and MFA refused all six. This asks a different
    question: over a window long enough to hold the text at her measured rate,
    where does the ASR say roughly what the .lab says?
    """
    n_words = len(EX._W.findall((SRC_AUDIO / f"{stem}.lab")
                                .read_text(encoding="utf-8",
                                           errors="replace").lower()))
    mask, fdur, dur = silence_runs(stem)
    need = n_words / wps * headroom
    if need >= dur:
        return {"stem": stem,
                "skip": f"{n_words} words need >={need:.0f}s, file is "
                        f"{dur:.0f}s -- nothing to crop"}
    a0, score = search_window(stem, need, mask, fdur, dur)
    if a0 is None:
        return {"stem": stem, "skip": "no whisper cache or too few content words"}
    a1 = min(dur, a0 + need)
    s0 = snap_out(mask, fdur, a0, -1, snap)
    s1 = snap_out(mask, fdur, a1, +1, snap)
    r_head = r_tail = score
    keep = float(mask[int(s0 / fdur):int(s1 / fdur)].sum()) * fdur
    tot = float(mask.sum()) * fdur
    # ⚠ A CROP THAT REMOVES NOTHING IS NOT A REPAIR. Several of these files
    # score a low coverage because MFA COMPRESSED the text into the head, not
    # because the audio holds a neighbouring product -- the anchors say the
    # text really does run to the end. Re-aligning identical input returns an
    # identical answer, so calling that a fix would quietly carry the defect
    # into the next build under a green label.
    trimmed = (dur - (s1 - s0)) / dur if dur else 0.0
    return {"stem": stem, "start": round(s0, 3), "end": round(s1, 3),
            "wav_s": round(dur, 2), "words": n_words,
            "need_s": round(need, 1), "match": r_head,
            "speech_kept": round(keep, 2), "speech_all": round(tot, 2),
            "trimmed": round(trimmed, 3),
            "noop": trimmed < 0.05,
            "kept_frac": round(keep / tot, 3) if tot else 0.0}


def crop_wav(src, dst, t0, t1):
    with wave.open(str(src), "rb") as w:
        sr, nf = w.getframerate(), w.getnframes()
        a = max(0, min(nf, int(t0 * sr)))
        b = max(a, min(nf, int(t1 * sr)))
        w.setpos(a)
        pcm = w.readframes(b - a)
        params = w.getparams()
    with wave.open(str(dst), "wb") as o:
        o.setnchannels(params.nchannels)
        o.setsampwidth(params.sampwidth)
        o.setframerate(sr)
        o.writeframes(pcm)


def link_or_copy(src, dst):
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def build_corpus(crops):
    """New corpus dir: hard links everywhere, real files for the crops."""
    DST_AUDIO.mkdir(parents=True, exist_ok=True)
    DST_TG.mkdir(parents=True, exist_ok=True)
    n_link = n_crop = 0
    for wav in sorted(SRC_AUDIO.glob("*.wav")):
        stem = wav.stem
        c = crops.get(stem)
        if c:
            crop_wav(wav, DST_AUDIO / wav.name, c["start"], c["end"])
            n_crop += 1
        else:
            link_or_copy(wav, DST_AUDIO / wav.name)
            n_link += 1
        for ext in SIDECARS:
            p = SRC_AUDIO / f"{stem}{ext}"
            if p.is_file():
                link_or_copy(p, DST_AUDIO / p.name)
        for ext in DERIVED:
            p = SRC_AUDIO / f"{stem}{ext}"
            # ⚠ A CROPPED FILE'S .f0 IS STALE BY EXACTLY THE CROP. Linking it
            # would hand the build a pitch track for audio that no longer
            # starts where the track says it does.
            if p.is_file() and not c:
                link_or_copy(p, DST_AUDIO / p.name)
        tg = SRC_TG / f"{stem}.TextGrid"
        # A cropped recording's old TextGrid is meaningless; leave it absent so
        # a forgotten MFA pass fails loudly instead of building from stale
        # boundaries. ⚠ And DELETE one adopted from an earlier plan -- the crop
        # moved, so that TextGrid now describes audio at a different offset and
        # would survive as a silent, plausible-looking wreck.
        stale = DST_TG / tg.name
        if c and stale.exists():
            stale.unlink()
        if tg.is_file() and not c:
            link_or_copy(tg, DST_TG / tg.name)
    return n_link, n_crop


def adopt(crops, raw):
    """Take ONLY the cropped recordings' TextGrids from a fresh MFA run.

    ⚠ THE OTHER 296 MUST KEEP THE BOUNDARIES THEY ALREADY HAD. MFA is run over
    the whole corpus so the cropped files get the same speaker adaptation they
    would have got in the real build -- aligning six files alone would adapt on
    six files' statistics and answer a different question. But adopting all 302
    would change every recording at once, and then a WER difference could not
    be attributed to the repair.
    """
    raw = Path(raw)
    n, miss = 0, []
    for stem in sorted(crops):
        p = raw / f"{stem}.TextGrid"
        if not p.is_file():
            miss.append(stem)
            continue
        link_or_copy(p, DST_TG / p.name)
        n += 1
    print(f"adopted {n} TextGrid(s) into {DST_TG}")
    if miss:
        print(f"⚠ MFA produced nothing for {len(miss)}:")
        for s in miss:
            print(f"    {s}")
    others = sum(1 for p in DST_TG.glob("*.TextGrid") if p.stem not in crops)
    print(f"{others} unchanged TextGrids carried over from the original build")
    return 0


def verify(crops):
    EX.AUDIO, EX.TG = DST_AUDIO, DST_TG
    EX.CROP.update({k: (v["start"], v["end"]) for k, v in crops.items()})
    stems = sorted(crops)
    have = [s for s in stems if (DST_TG / f"{s}.TextGrid").is_file()]
    if not have:
        print(f"no TextGrids in {DST_TG} -- run MFA first")
        return 1
    before_e = {r["stem"]: r for r in json.loads(
        (DATA / "vb_extent.json").read_text(encoding="utf-8"))["rows"]}
    before_d = {r["stem"]: r for r in json.loads(
        (DATA / "vb_drift.json").read_text(encoding="utf-8"))["rows"]
        if "spread_s" in r}
    rows = {r["stem"]: r for r in EX.screen(have)}
    print(f"{'stem':<40s} {'cover':>13s} {'offset':>15s} {'spread':>15s}  "
          f"verdict")
    good, bad = [], []
    for s in have:
        d = EX.drift_one(s) or {}
        b_e, b_d = before_e.get(s, {}), before_d.get(s, {})
        a_e = rows.get(s, {})
        cov = (b_e.get("cover", 0), a_e.get("cover", 0))
        off = (abs(b_d.get("median_dt", 0)), abs(d.get("median_dt", 0)))
        spr = (b_d.get("spread_s", 0), d.get("spread_s", 0))
        ok = (cov[1] >= 0.90 and off[1] <= 3.0 and spr[1] <= 3.0)
        (good if ok else bad).append(s)
        print(f"{s:<40s} {cov[0]:6.3f}->{cov[1]:6.3f} "
              f"{off[0]:7.1f}->{off[1]:6.1f}s {spr[0]:7.1f}->{spr[1]:6.1f}s  "
              f"{'PASS' if ok else 'STILL BAD'}")
    print(f"\n{len(good)} recovered, {len(bad)} still failing")
    if bad:
        print("exclude these from the build rather than keeping them:")
        for s in bad:
            print(f"    {s}")
    (DATA / "vb_recrop_verify.json").write_text(
        json.dumps({"recovered": good, "failed": bad}, indent=1),
        encoding="utf-8")
    print(f"-> {DATA / 'vb_recrop_verify.json'}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--adopt", default=None,
                    help="MFA output dir; take the cropped stems' TextGrids "
                         "from it and leave every other recording alone")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--snap", type=float, default=2.0,
                    help="how far a crop edge may walk to reach silence")
    ap.add_argument("--cover", type=float, default=0.90)
    ap.add_argument("--offset", type=float, default=3.0)
    ap.add_argument("--spread", type=float, default=3.0)
    a = ap.parse_args()

    if a.verify or a.adopt:
        if not PLAN.is_file():
            print(f"no plan at {PLAN}", file=sys.stderr)
            return 1
        crops = json.loads(PLAN.read_text(encoding="utf-8"))["crops"]
        if a.adopt:
            return adopt(crops, a.adopt)
        return verify(crops)

    bad = flagged(a.cover, a.offset, a.spread)
    wps, lo, hi, n_ok = word_rate()
    print(f"speaking rate from {n_ok} cleanly-aligned recordings: "
          f"median {wps:.2f} w/s   p5 {lo:.2f}   p95 {hi:.2f}")
    print(f"{len(bad)} recordings fail the alignment checks\n")
    crops, skipped, noop = {}, [], []
    for stem in sorted(bad):
        p = plan_one(stem, a.snap, wps)
        if "skip" in p:
            skipped.append((stem, p["skip"], bad[stem]["why"]))
            continue
        if p["noop"]:
            noop.append((stem, p, bad[stem]["why"]))
            continue
        crops[stem] = p
    print(f"{len(crops)} croppable\n")
    print(f"{'stem':<40s} {'wav':>7s} {'words':>6s} {'crop span':>17s} "
          f"{'cut':>5s} {'match':>6s}  why")
    for stem, p in sorted(crops.items()):
        span = f"{p['start']:.1f}-{p['end']:.1f}s"
        print(f"{stem:<40s} {p['wav_s']:7.1f} {p['words']:6d} {span:>17s} "
              f"{p['trimmed']:5.0%} {p['match']:6.2f}  "
              f"{', '.join(bad[stem]['why'])}")
    if noop:
        print(f"\n{len(noop)} where the best window is the whole file -- the "
              f"text needs nearly all of it at her rate, so there is no "
              f"neighbouring product to cut away:")
        for stem, p, why in noop:
            print(f"    {stem:<40s} {p['words']:4d} words need "
                  f"{p['need_s']:6.1f}s of {p['wav_s']:6.1f}s   "
                  f"({', '.join(why)})")
    if skipped:
        print(f"\n{len(skipped)} cannot be planned at all:")
        for stem, why, orig in skipped:
            print(f"    {stem:<40s} {why}   ({', '.join(orig)})")
    print(f"\n=> {len(crops)} to repair, "
          f"{len(noop) + len(skipped)} to exclude if the build says so")
    PLAN.write_text(json.dumps(
        {"crops": crops,
         "noop": [s for s, _, _ in noop],
         "unplannable": [s for s, _, _ in skipped]},
        indent=1), encoding="utf-8")
    print(f"\n-> {PLAN}")
    if not a.write:
        print("plan only -- re-run with --write to build the corpus")
        return 0

    n_link, n_crop = build_corpus(crops)
    print(f"\n{DST_AUDIO}\n  {n_link} linked, {n_crop} cropped")
    raw = DST_TG.parent / (DST_TG.name + "_raw")
    print("\nnext, in order:")
    print(f"  1. conda run -n mfa mfa align \"{DST_AUDIO}\" "
          f"\"{DATA / 'vb_donna.dict'}\" english_us_arpa \"{raw}\" "
          f"--single_speaker --clean -j 20")
    print(f"  2. python vb_recrop.py --adopt \"{raw}\"")
    print(f"  3. python vb_f0.py --dir \"{DST_AUDIO}\" --select nonexistent")
    print("  4. python vb_recrop.py --verify")
    return 0


if __name__ == "__main__":
    sys.exit(main())
