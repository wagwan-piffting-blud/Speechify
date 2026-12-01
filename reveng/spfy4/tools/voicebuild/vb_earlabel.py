#!/usr/bin/env python3
"""Let the EAR define the target, then find which measurement tracks it.

Every seam instrument here was built from a hypothesis and then checked against
jill. That worked until it did not: the corrected-voicing arm cut the
cross-recording pitch step 1.27 -> 0.91 st, and the listener reported it "did
NOT touch what I am hearing". A metric that moves while the percept does not is
not measuring the percept, however clean its controls are.

So this inverts the order. It cuts short clips from the render, hands them over
UNLABELLED and in shuffled order, and only afterwards asks which measurement
separates the ones the ear marked from the ones it did not.

⭐⭐ THE CONTROL IS A CLIP WITH NO JOIN IN IT. "Joins are hard" is a
HYPOTHESIS, not an observation -- the observation is "this bit sounds wrong".
If join-free clips get marked just as often, the percept is not about joins at
all, and every instrument built so far has been aimed at the wrong thing. That
result would be worth more than a confirmation.

⚠ NOTHING ABOUT A CLIP MAY CUE THE ANSWER. Clips are level-normalised so a
loud one does not stand out, given a 10 ms fade so the CUT does not click, and
named by index only. The manifest that says what each one is gets written to a
separate file that the listener does not need to open.

    py vb_earlabel.py make --voice /home/wags/ctmp/crsmara_lvl18 <texts...>
        -> /home/wags/ctmp/earlabel/clip_01.wav ... and SHEET.txt

    py vb_earlabel.py score --labels "3,7,12,18"
        -> which of 14 candidate measurements separates them, with an AUC and
           a permutation p, and a control metric that must NOT separate
"""
import argparse
import json
import os
import random
import sys
import wave
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)
from vb_stemclass import stem_is_synth  # noqa: E402

from vb_durstat import Voice, render          # noqa: E402
from vb_runlevel import units_of, names_of    # noqa: E402
from vb_pitchcmp import f0_track              # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SR = 8000
OUT = Path(r"/home/wags/ctmp/earlabel")
PAD = 0.35              # seconds either side of the centre
FADE = int(0.010 * SR)


def clip_metrics(x, ft, fh, b, units, i, fi):
    """Everything measurable about the seam at unit index i, sample b.

    Deliberately a WIDE battery, including several that are expected to fail.
    A battery with only plausible members cannot tell you that your whole
    family of hypotheses is wrong.
    """
    m = {}
    w = int(0.025 * SR)
    lo = max(b - w, 0)
    hi = min(b + w, len(x))
    L, R = x[lo:b], x[b:hi]
    if len(L) < 40 or len(R) < 40:
        return None

    # 1. pitch step across the boundary
    c = b / float(SR)
    lm = (ft >= c - 0.025) & (ft < c)
    rm = (ft >= c) & (ft < c + 0.025)
    if lm.sum() >= 3 and rm.sum() >= 3:
        m["f0_step_st"] = abs(12.0 * np.log2(np.median(fh[rm])
                                             / np.median(fh[lm])))
    else:
        m["f0_step_st"] = 0.0
    m["voiced_both"] = float(lm.sum() >= 3 and rm.sum() >= 3)

    # 2. level step
    rl = float(np.sqrt((L ** 2).mean()) + 1e-12)
    rr = float(np.sqrt((R ** 2).mean()) + 1e-12)
    m["level_step_db"] = abs(20.0 * np.log10(rr / rl))

    # 3. spectral distance
    n = min(len(L), len(R))
    A = np.log(np.abs(np.fft.rfft(L[-n:] * np.hanning(n))) + 1e-9)
    Z = np.log(np.abs(np.fft.rfft(R[:n] * np.hanning(n))) + 1e-9)
    A = A - A.mean()
    Z = Z - Z.mean()
    d = np.linalg.norm(A) * np.linalg.norm(Z)
    m["spec_dist"] = 1.0 - float(A @ Z / d) if d > 0 else 0.0

    # 4. spectral TILT step -- a duller unit beside a brighter one
    def tilt(s):
        S = np.abs(np.fft.rfft(s * np.hanning(len(s)))) + 1e-9
        f = np.linspace(0, SR / 2, len(S))
        return float(np.polyfit(np.log(f + 50.0), np.log(S), 1)[0])
    m["tilt_step"] = abs(tilt(L) - tilt(R))

    # 5. phase / click
    dd = np.abs(np.diff(x[max(b - 160, 1):min(b + 160, len(x))]))
    ref = float(np.median(dd)) + 1e-12
    m["dmax_ratio"] = float(dd[max(len(dd) // 2 - 3, 0):
                               len(dd) // 2 + 3].max()) / ref

    # 6. structure around the seam
    u0, u1 = units[i - 1], units[i]
    m["cross_rec"] = float(fi[u1["uid"]] != fi[u0["uid"]]) \
        if u1["uid"] < len(fi) and u0["uid"] < len(fi) else 0.0
    m["is_join"] = float(u1["uid"] != u0["uid"] + 1)
    m["left_ms"] = float(u0["ms"])
    m["right_ms"] = float(u1["ms"])
    m["min_ms"] = float(min(u0["ms"], u1["ms"]))
    # how chopped is the neighbourhood -- distinct recordings in +-5 units
    lo_i, hi_i = max(i - 5, 0), min(i + 5, len(units))
    recs = {int(fi[u["uid"]]) for u in units[lo_i:hi_i]
            if u["uid"] < len(fi)}
    m["recs_near"] = float(len(recs))
    runs = sum(1 for k in range(lo_i + 1, hi_i)
               if units[k]["uid"] != units[k - 1]["uid"] + 1)
    m["joins_near"] = float(runs)
    # ⚠ CONTROL METRIC: the sample offset. It cannot possibly cause a percept,
    # so if it "separates" the labels the test is overfitting and the p values
    # below are meaningless.
    m["ctl_position"] = float(b)
    return m


def join_branches(voice, text):
    """{(prev_uid, curr_uid): branch} from SPFY_JOIN_DUMP on the same text.

    ⭐ WHY THIS AND NOT `is_join`. Local density survived five rounds while
    every single-seam metric died -- but jill's density MATCHES ours (2.59
    joins per window against our 2.45), so density cannot itself be the defect.
    What differs is what those joins COST: jill prices ~3% of hers at the flat
    miss, we price 62%. An unpriced edge is one the DP chose blind, so a dense
    region of them is several blind choices in a row. That is the quantity to
    test, and it needs the engine's own branch, not a guess.
    """
    import subprocess
    import tempfile
    from vb_durstat import SYNTH_EXE
    fd, jd = tempfile.mkstemp(suffix=".ndjson")
    os.close(fd)
    fd, wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    fd, src = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    Path(src).write_text(text, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_JOIN_DUMP"] = jd
    subprocess.run([str(SYNTH_EXE), str(voice.vin), str(voice.vdb),
                    str(voice.vcf), "-f", src, wav],
                   capture_output=True, env=env, timeout=1800)
    out = {}
    with open(jd, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"join"' not in line:
                continue
            try:
                j = json.loads(line)
            except ValueError:
                continue
            out[(int(j["prev_jk"]), int(j["curr_uid"]))] = j.get("path", "?")
    return out


def pool_sizes(voice, text):
    """{uid: pool_n} for the units the DP picked, from the tracer.

    ⭐⭐ THE MEAN HID THIS. Our mean pool is 82 candidates against jill's 52 --
    the biggest inventory of the three -- but our MEDIAN is 12 against her 39,
    p10 is 1 against her 10, and 29.1% of our slots offer 5 candidates or fewer
    against her 5.3%. The distribution is bimodal: enormous pools on common
    phones, and a starved tail where the DP has no choice at all. On melbourne,
    the one word marked in two independent blind rounds, the twelve slots
    offered 3,3,3,3,2,2,12,12,2,2,12,12 candidates against jill's
    45,72,54,74,37,24,19,30,45,49,6,6 -- and `tc == best` in ten of ours,
    meaning the winner was the ONLY thing on offer.

    A unit taken because nothing else existed is wrong for its whole duration,
    not at its edges. No seam metric can see it, which is why eight of them
    didn't.
    """
    import subprocess
    import tempfile
    TRACE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth_trace")
    fd, wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    fd, src = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    Path(src).write_text(text, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    r = subprocess.run([str(TRACE), "--trace-stream", str(voice.vin),
                        str(voice.vdb), str(voice.vcf), "-f", src, wav],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, timeout=1800)
    slot_n, out = {}, {}
    for line in r.stdout.splitlines():
        if not line.startswith('{"stage"'):
            continue
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if j["stage"] == "slot":
            slot_n[j["data"]["slot"]] = j["data"]["pool_n"]
        elif j["stage"] == "pick":
            out[j["data"]["uid"]] = slot_n.get(j["data"]["slot"], 0)
    return out


def make(a):
    OUT.mkdir(parents=True, exist_ok=True)
    for f in OUT.glob("*"):
        if f.is_file():
            f.unlink()
    v = Voice(a.voice)
    fi = units_of(a.voice)
    names = names_of(a.voice)
    cands = []
    for t in a.texts:
        p = Path(t)
        res = render(v, p.read_text(encoding="utf-8", errors="replace"),
                     str(OUT / "work"), f"{v.label}_{p.stem}")
        wav = OUT / "work" / f"{v.label}_{p.stem}.wav"
        with wave.open(str(wav)) as w:
            x = np.frombuffer(w.readframes(w.getnframes()),
                              dtype=np.int16).astype(np.float64) / 32768.0
        ft, fh = f0_track(wav)
        br = join_branches(v, p.read_text(encoding="utf-8", errors="replace"))
        pn = pool_sizes(v, p.read_text(encoding="utf-8", errors="replace"))
        uu = res["units"]
        pos, acc = [], 0.0
        for u in uu:
            pos.append(acc)
            acc += u["ms"] / 1000.0
        for i in range(1, len(uu)):
            if uu[i - 1]["phone"] == "pau" or uu[i]["phone"] == "pau":
                continue
            b = int(round(pos[i] * SR))
            if b < PAD * SR or b > len(x) - PAD * SR:
                continue
            m = clip_metrics(x, ft, fh, b, uu, i, fi)
            if m is None:
                continue
            m["word"] = uu[i]["word"]
            m["phones"] = f"{uu[i-1]['phone']}|{uu[i]['phone']}"
            m["text"] = p.stem
            # ⭐ PHONE CONTENT OF THE WHOLE CLIP, not just the boundary pair.
            # Both label rounds marked words containing /er/ or /el/ --
            # melbourne, vehicle, cover, northern, emeralda -- and no metric in
            # the battery encodes phone identity, so it could not have found
            # that however many rounds were run. Rhotics and syllabic liquids
            # are the classic hard case for concatenation: F3 is low and moves
            # continuously, so a mismatch is audible where a stop's is not.
            span = [u for k, u in enumerate(uu)
                    if abs(pos[k] - pos[i]) <= a.pad]
            ph = {u["phone"] for u in span}
            m["clip_phones"] = " ".join(sorted(ph))
            m["has_er"] = float("er" in ph)
            m["has_el"] = float("el" in ph)
            m["has_r"] = float("r" in ph)
            m["has_l"] = float("l" in ph)
            m["has_rhotic"] = float(bool(ph & {"er", "r"}))
            m["has_liquid"] = float(bool(ph & {"er", "r", "el", "l"}))

            def branch(k):
                return br.get((uu[k - 1]["uid"], uu[k]["uid"]), "same_rec")
            this = branch(i)
            m["is_miss"] = float(this.startswith("miss"))
            m["is_hit"] = float(this.startswith("hash"))
            lo_j = max(i - 5, 1)
            hi_j = min(i + 5, len(uu))
            bs = [branch(k) for k in range(lo_j, hi_j)]
            m["misses_near"] = float(sum(1 for s in bs
                                         if s.startswith("miss")))
            m["hits_near"] = float(sum(1 for s in bs if s.startswith("hash")))

            # ⭐⭐ WHERE DID THE AUDIO COME FROM. Across every round the marked
            # clips are LESS likely to contain a join than the unmarked ones
            # (is_join AUC 0.12; not one marked clip had a miss at its own
            # boundary). A defect that lives inside CONTIGUOUS audio is not a
            # concatenation artefact at all -- it is a property of the
            # recording being played. 30.5% of our units come from StyleTTS2
            # renders rather than her real audio, and no acoustic seam metric
            # would ever have caught that.
            src = [names[int(fi[u["uid"]])] for u in span
                   if u["uid"] < len(fi) and int(fi[u["uid"]]) < len(names)]
            syn = [s for s in src if stem_is_synth(s)]
            m["synth_share"] = float(len(syn)) / max(len(src), 1)
            m["any_synth"] = float(bool(syn))
            m["all_synth"] = float(len(syn) == len(src) and bool(src))

            # Pool starvation over the clip: the DP's freedom of choice here.
            ps = [pn.get(u["uid"]) for u in span]
            ps = [x for x in ps if x]
            if ps:
                m["pool_min"] = float(min(ps))
                m["pool_med"] = float(np.median(ps))
                m["n_starved"] = float(sum(1 for x in ps if x <= 5))
            else:
                m["pool_min"] = m["pool_med"] = m["n_starved"] = 0.0
            cands.append((m, x, b))

    rng = random.Random(a.seed)
    if a.sample == "balanced":
        # ⭐ POWER, NOT DISCOVERY. Two uniform rounds put every mark on a word
        # containing /er/ or /el/ -- melbourne, vehicle, cover, northern,
        # emeralda -- but 3 positives out of 30 cannot reach significance
        # whatever the effect. A set built HALF with the feature and half
        # without turns the same listening effort into a test that can fail.
        key = a.balance_on
        vals = np.array([c[0].get(key, 0.0) for c in cands])
        # A binary feature splits at 0.5; a COUNT (joins_near, recs_near) has
        # to split at its own median or "balanced" silently means 90/10.
        if a.extreme is not None:
            # ⭐ A CONFIRMATION SET, NOT A DISCOVERY SET. A median split asks
            # whether the metric orders clips; an extreme split asks whether it
            # PREDICTS. If windows with >=N misses are not obviously worse than
            # windows with zero, the metric is finished whatever its AUC was.
            yes = [c for c in cands if c[0].get(key, 0.0) >= a.extreme]
            no = [c for c in cands if c[0].get(key, 0.0) <= 0.0]
        else:
            thr = 0.5 if set(np.unique(vals)) <= {0.0, 1.0} \
                else float(np.median(vals))
            yes = [c for c in cands if c[0].get(key, 0.0) > thr]
            no = [c for c in cands if c[0].get(key, 0.0) <= thr]
        h = a.n_clips // 2
        # spread each group over the render rather than taking a contiguous
        # block, so position cannot stand in for the feature
        def spread(g, n):
            n = min(n, len(g))
            return [g[int(k * (len(g) - 1) / max(n - 1, 1))] for k in range(n)]
        pick = spread(yes, h) + spread(no, a.n_clips - h)
        print(f"  balanced on {key}: {len(yes)} with, {len(no)} without "
              f"available")
    elif a.sample == "uniform":
        # ⛔⛔ ROUND 1 SAMPLED AT JOINS, WHICH IS A HYPOTHESIS, AND THE EAR
        # REFUTED IT: 21 of 24 clips were fine, including 16 containing a
        # cross-recording join, and two of the three marks were located at the
        # clip END -- 350 ms from the seam every metric was evaluated at.
        # Uniform sampling has no hypothesis in it. Whatever the ear marks is
        # then localised to one clip length, and the metrics can be asked
        # afterwards which of them lives there.
        step = max(len(cands) // a.n_clips, 1)
        pick = cands[::step][:a.n_clips]
    else:
        joins = [c for c in cands if c[0]["is_join"]]
        plain = [c for c in cands if not c[0]["is_join"]]
        joins.sort(key=lambda c: c[0]["f0_step_st"])
        n_j = min(a.n_join, len(joins))
        pick = [joins[int(k * (len(joins) - 1) / max(n_j - 1, 1))]
                for k in range(n_j)]
        pick += rng.sample(plain, min(a.n_control, len(plain)))
    rng.shuffle(pick)

    man, sheet = [], []
    pad = a.pad
    for k, (m, x, b) in enumerate(pick, 1):
        lo = max(b - int(pad * SR), 0)
        hi = min(b + int(pad * SR), len(x))
        s = x[lo:hi].copy()
        pk = float(np.abs(s).max())
        if pk > 0:
            s *= 0.85 / pk           # level cue removed
        s[:FADE] *= np.linspace(0, 1, FADE)
        s[-FADE:] *= np.linspace(1, 0, FADE)
        path = OUT / f"clip_{k:02d}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes((s * 32767).astype("<i2").tobytes())
        m["clip"] = k
        man.append(m)
        sheet.append(f"  clip_{k:02d}.wav   (word: {m['word']})")

    (OUT / "MANIFEST.json").write_text(json.dumps(man, indent=1),
                                       encoding="utf-8")
    (OUT / "SHEET.txt").write_text(
        "Listen to each clip. Mark the ones where you hear the defect.\n"
        "Reply with just the numbers, e.g.  3,7,12,18\n"
        "There is no right answer and no fixed count -- some of these have no\n"
        "join in them at all, which is the point.\n\n"
        + "\n".join(sheet) + "\n", encoding="utf-8")
    print(f"{len(pick)} clips -> {OUT}")
    print(f"  {sum(1 for m in man if m['is_join'])} contain a join, "
          f"{sum(1 for m in man if not m['is_join'])} do not (control)")
    print(f"  {sum(1 for m in man if m['cross_rec'])} cross-recording")
    print(f"\nopen {OUT / 'SHEET.txt'}")
    return 0


def auc(pos, neg):
    """P(a random positive scores above a random negative). 0.5 = nothing."""
    if not len(pos) or not len(neg):
        return 0.5
    a = np.concatenate([pos, neg])
    r = a.argsort().argsort().astype(float) + 1.0
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2.0)
                 / (len(pos) * len(neg)))


def score(a):
    man = json.loads((OUT / "MANIFEST.json").read_text(encoding="utf-8"))
    marked = {int(x) for x in a.labels.replace(" ", "").split(",") if x}
    y = np.array([1.0 if m["clip"] in marked else 0.0 for m in man])
    print(f"{int(y.sum())} of {len(y)} clips marked\n")
    if y.sum() == 0 or y.sum() == len(y):
        print("every clip or no clip was marked -- nothing to separate")
        return 1

    keys = [k for k in man[0]
            if k not in ("clip", "word", "phones", "text", "clip_phones")]
    rng = np.random.default_rng(7)
    rows = []
    for k in keys:
        v = np.array([float(m[k]) for m in man])
        if v.std() < 1e-12:
            continue
        A = auc(v[y == 1], v[y == 0])
        # permutation p on |AUC-0.5|, because n is small and the battery is wide
        obs = abs(A - 0.5)
        cnt = 0
        for _ in range(20000):
            yy = rng.permutation(y)
            if abs(auc(v[yy == 1], v[yy == 0]) - 0.5) >= obs:
                cnt += 1
        rows.append((abs(A - 0.5), A, (cnt + 1) / 20001.0, k,
                     float(v[y == 1].mean()), float(v[y == 0].mean())))
    rows.sort(reverse=True)
    print(f"  {'metric':<16s} {'AUC':>6s} {'perm p':>8s} {'marked':>10s} "
          f"{'unmarked':>10s}")
    for _s, A, p, k, mu1, mu0 in rows:
        star = " <<<" if p < 0.05 else ""
        print(f"  {k:<16s} {A:>6.2f} {p:>8.4f} {mu1:>10.2f} {mu0:>10.2f}{star}")
    print("\n⚠ `ctl_position` must NOT separate. If it does, the battery is "
          "overfitting\n  and nothing above it can be trusted either.")
    print(f"⚠ {len(rows)} metrics tested, so a lone p just under 0.05 is "
          f"expected by chance.\n  Read the AUC size and whether the winner "
          f"makes mechanical sense.")
    return 0


def scan(a):
    """Re-score using the WORST value anywhere in the clip, not the centre.

    ⛔ THE FIRST ROUND MEASURED THE WRONG PLACE. Clips are centred on a seam by
    construction, and the listener located two of the three marks at the END of
    the clip -- "the very tail end has an audible pop". Every metric in the
    battery was evaluated at the centre, so it could not have seen them, and
    "nothing separates" was partly a statement about the instrument.

    So sweep each metric across the whole clip and keep the extreme, plus where
    it happened. A defect anywhere in the audio the ear judged is now in scope.
    """
    man = json.loads((OUT / "MANIFEST.json").read_text(encoding="utf-8"))
    marked = {int(x) for x in a.labels.replace(" ", "").split(",") if x}
    rows = []
    for m in man:
        p = OUT / f"clip_{m['clip']:02d}.wav"
        with wave.open(str(p)) as w:
            x = np.frombuffer(w.readframes(w.getnframes()),
                              dtype=np.int16).astype(np.float64) / 32768.0
        # ⚠ skip the fades, or the tool's own 10 ms ramp becomes the finding
        step = int(0.005 * SR)
        win = int(0.025 * SR)
        best = {}
        for b in range(FADE + win, len(x) - FADE - win, step):
            L, R = x[b - win:b], x[b:b + win]
            rl = float(np.sqrt((L ** 2).mean()) + 1e-12)
            rr = float(np.sqrt((R ** 2).mean()) + 1e-12)
            if max(rl, rr) < 3e-3:
                continue                     # silence has no audible step
            cand = {"level_step_db": abs(20.0 * np.log10(rr / rl))}
            n = len(L)
            A = np.log(np.abs(np.fft.rfft(L * np.hanning(n))) + 1e-9)
            Z = np.log(np.abs(np.fft.rfft(R * np.hanning(n))) + 1e-9)
            A = A - A.mean()
            Z = Z - Z.mean()
            d = np.linalg.norm(A) * np.linalg.norm(Z)
            cand["spec_dist"] = 1.0 - float(A @ Z / d) if d > 0 else 0.0
            dd = np.abs(np.diff(x[b - win:b + win]))
            cand["dmax_ratio"] = float(dd.max()) / (float(np.median(dd)) + 1e-12)
            for k, val in cand.items():
                if val > best.get(k, (-1e9, 0))[0]:
                    best[k] = (val, b)
        rows.append((m["clip"], m["clip"] in marked, best,
                     m["word"], len(x)))

    print(f"{'clip':>5s} {'mark':>5s} {'word':<12s} "
          f"{'lvl dB':>7s} {'@%':>4s} {'spec':>6s} {'@%':>4s} "
          f"{'dmax':>6s} {'@%':>4s}")
    for c, mk, b, word, n in rows:
        def f(k):
            if k not in b:
                return f"{'--':>7s} {'--':>4s}"
            v, at = b[k]
            return f"{v:>7.2f} {100.0*at/n:>4.0f}"
        print(f"{c:>5d} {'*' if mk else '':>5s} {word[:12]:<12s} "
              f"{f('level_step_db')} {f('spec_dist')} {f('dmax_ratio')}")

    print()
    y = np.array([1.0 if mk else 0.0 for _c, mk, _b, _w, _n in rows])
    print(f"  {'metric (worst in clip)':<24s} {'AUC':>6s} {'marked':>9s} "
          f"{'unmarked':>9s}")
    for k in ("level_step_db", "spec_dist", "dmax_ratio"):
        v = np.array([b.get(k, (0.0, 0))[0] for _c, _m, b, _w, _n in rows])
        A = auc(v[y == 1], v[y == 0])
        print(f"  {k:<24s} {A:>6.2f} {v[y==1].mean():>9.2f} "
              f"{v[y==0].mean():>9.2f}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sn = sub.add_parser("scan")
    sn.add_argument("--labels", required=True)
    mk = sub.add_parser("make")
    mk.add_argument("texts", nargs="+")
    mk.add_argument("--voice", required=True)
    mk.add_argument("--n-join", type=int, default=16)
    mk.add_argument("--n-control", type=int, default=8)
    mk.add_argument("--sample", choices=("join", "uniform", "balanced"),
                    default="join")
    mk.add_argument("--balance-on", default="has_rhotic")
    mk.add_argument("--extreme", type=float, default=None,
                    help="confirmation split: one group at or above this "
                         "value, the other at zero, instead of a median split")
    mk.add_argument("--n-clips", type=int, default=30)
    mk.add_argument("--pad", type=float, default=PAD,
                    help="seconds either side. SHORTER localises the defect "
                         "better: round 1 used 0.35 and the ear placed two "
                         "marks 'at the end', 350 ms from anything measured")
    mk.add_argument("--seed", type=int, default=20260818)
    sc = sub.add_parser("score")
    sc.add_argument("--labels", required=True)
    a = ap.parse_args()
    return {"make": make, "score": score, "scan": scan}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
