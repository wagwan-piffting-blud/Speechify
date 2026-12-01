#!/usr/bin/env python3
"""Find units whose AUDIO does not match their LABEL, using neither the FE nor
the aligner.

WHY NOTHING ELSE CAN. `vb_dict.py` builds MFA's dictionary FROM the FE, so for
a one-entry word the aligner force-fits the FE's phones onto the audio. Run
`check_keep.py` and every unit in the broken word reads OK:

    'keep': k(cape)  k,iy,iy,p(ALKI)  p(pampa)      <- all six agree
    but Alki Point is "al-KYE", so those /iy/ halves are really /ay/,
    and the ear hears "kipe".

english_us_arpa.dict contains `alki AE1 L K IY0` too, so a reference lexicon
corroborates the error. The gazetteer misses it (Alki is a Seattle point, not
an incorporated city). It occurs ONCE in 54,512 word tokens -- and with only
190 distinct recordings, once is enough: nothing competes for that context, so
the bad half-phone is permanently in reach of every ordinary word needing /iy/.

The one thing that cannot be talked into agreeing with the FE is the waveform.
This scores every sonorant unit's FORMANTS against the distribution its own
label actually has, and reports the ones a different label explains better.

HALF-PARITY IS NOT OPTIONAL. A unit is a half-phone, and the second half of
/ay/ genuinely resembles /iy/ -- that is what a diphthong IS. Pooling halves
would hide the real signal (the FIRST half of /ay/ is /aa/-like, nothing like
/iy/) under a fake one. Models are keyed (label, is_first_half).

CONTROLS RUN AND PRINT BEFORE ANY FINDING, because a detector nobody has seen
fail is not evidence:

  ceiling    units from words occurring >=21x -- the bulk of the corpus, taken
             as correct. Their flag rate IS the false-positive rate, and the
             threshold is chosen to put it at --fpr.
  anti       real /ay/ units scored AS IF labelled /iy/. If the detector
             cannot catch a mislabel that was planted on purpose, it cannot
             catch a real one. Reported as detection rate at the same
             threshold.
  identity   units scored under their own label with nothing changed. Must
             come back at ~the ceiling rate; anything else means the scoring
             path differs between arms.

⚠ 8 kHz audio, so the formant ceiling is 3800 Hz and F3 is unreliable. F1/F2
carry vowel identity; that is enough and the models only cover sonorants.

  python vb_acoustaudit.py [arm] [--fpr 0.05] [--jobs 20] [--report 60]
"""
import argparse
import os
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

AUDIO = (r"/home/wags/Documents/Speechify/reveng/en-US/donnast2"
         r"/output/audio")
CACHE = r"/home/wags/ctmp/acoustaudit_{arm}.npz"
# Formants only mean something in sonorants. Obstruents are excluded rather
# than modelled badly -- a /k/ that is really a /t/ needs a different feature.
SONOR = set("aa ae ah ao aw ay eh er ey ih iy ow oy uh uw ax ix "
            "el en l r w y m n ng".split())
PTS = (0.2, 0.5, 0.8)


def formants_for(job):
    """(stem, [(uid, t0, dur_s)]) -> (uids, feats) sampled from the wav."""
    import parselmouth
    stem, units = job
    path = os.path.join(AUDIO, stem + ".wav")
    if not os.path.exists(path):
        return np.zeros(0, np.int64), np.zeros((0, 2 * len(PTS)), np.float32)
    snd = parselmouth.Sound(path)
    fm = snd.to_formant_burg(time_step=0.005, max_number_of_formants=4,
                             maximum_formant=3800.0, window_length=0.025,
                             pre_emphasis_from=50.0)
    uids = np.empty(len(units), np.int64)
    out = np.full((len(units), 2 * len(PTS)), np.nan, np.float32)
    for i, (uid, t0, dur) in enumerate(units):
        uids[i] = uid
        for j, frac in enumerate(PTS):
            t = t0 + frac * dur
            out[i, 2 * j] = fm.get_value_at_time(1, t)
            out[i, 2 * j + 1] = fm.get_value_at_time(2, t)
    return uids, out


def fit(x, trim=0.10):
    """Mean/precision of a Gaussian, refit after dropping the worst `trim`.

    ⚠ The corpus this is fit on ALREADY contains the mislabels being hunted.
    One trimmed pass keeps a handful of bad units from widening the model
    enough to excuse themselves.
    """
    mu = x.mean(0)
    cov = np.cov(x.T) + np.eye(x.shape[1]) * 1e3
    try:
        p = np.linalg.inv(cov)
    except np.linalg.LinAlgError:
        return None
    d = np.einsum("ij,jk,ik->i", x - mu, p, x - mu)
    keep = d <= np.quantile(d, 1.0 - trim)
    if keep.sum() < x.shape[1] * 3:
        keep = np.ones(len(x), bool)
    x = x[keep]
    mu = x.mean(0)
    cov = np.cov(x.T) + np.eye(x.shape[1]) * 1e3
    try:
        p = np.linalg.inv(cov)
    except np.linalg.LinAlgError:
        return None
    s, ld = np.linalg.slogdet(cov)
    if s <= 0:
        return None
    return mu, p, ld


def loglik(x, m):
    mu, p, ld = m
    d = x - mu
    return -0.5 * (np.einsum("ij,jk,ik->i", d, p, d) + ld)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("arm", nargs="?", default="crsmaraA")
    ap.add_argument("--tg", default=r"/home/wags/ctmp/donnast2_tg8")
    ap.add_argument("--fpr", type=float, default=0.05)
    ap.add_argument("--jobs", type=int, default=20)
    ap.add_argument("--report", type=int, default=60)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--tsv", default=r"/home/wags/ctmp/acoustaudit.tsv")
    a = ap.parse_args()

    from vb_uidsrc import Src
    src = Src(a.arm, tg=a.tg)
    half = src.raw[:, src.off["is_first_half"]].astype(np.int8)

    jobs = defaultdict(list)
    meta = {}
    for u in range(src.n):
        w = src.where(u)
        if not w:
            continue
        lab = src.names.get(int(src.pc[u]))
        if lab not in SONOR:
            continue
        stem, abs_ms = w
        dur = int(src.dur[u]) / 1000.0
        if dur <= 0.005:
            continue
        jobs[stem].append((u, abs_ms / 1000.0, dur))
        meta[u] = (stem, lab, int(half[u]))
    print(f"{a.arm}: {len(meta):,} sonorant units across {len(jobs):,} "
          f"recordings")

    cache = CACHE.format(arm=a.arm)
    if os.path.exists(cache) and not a.refresh:
        z = np.load(cache)
        uids, feats = z["uids"], z["feats"]
        print(f"  formants from cache {cache}")
    else:
        chunks = []
        with ProcessPoolExecutor(max_workers=a.jobs) as ex:
            for k, r in enumerate(ex.map(formants_for, list(jobs.items()),
                                         chunksize=4)):
                chunks.append(r)
                if (k + 1) % 200 == 0:
                    print(f"    {k+1}/{len(jobs)} recordings", flush=True)
        uids = np.concatenate([c[0] for c in chunks])
        feats = np.concatenate([c[1] for c in chunks])
        np.savez_compressed(cache, uids=uids, feats=feats)
        print(f"  wrote {cache}")

    ok = np.isfinite(feats).all(1)
    uids, feats = uids[ok], feats[ok]
    print(f"  {len(uids):,} units have a complete F1/F2 track "
          f"({100.0*len(uids)/max(len(meta),1):.1f}%)")

    # ⚠⚠ REJECT IMPLAUSIBLE TRACKS BEFORE MODELLING OR SCORING.
    # Burg tracking on 8 kHz audio drops and swaps formants, and the failures
    # are not subtle: `bluefield` and `baxley` were flagged on units reading
    # F1 = 143 and 157 Hz, which is BELOW this speaker's F0 and therefore not
    # a first formant at all. Left in, that garbage both widens every model
    # and generates its own findings -- it produced two of the top five
    # "rare words the audio contradicts", neither of them real.
    #
    # The bounds are physiological, not tuned: F1 spans roughly 250-1100 Hz
    # across vowels, F2 sits above F1 and below the 3800 Hz ceiling.
    f1 = feats[:, 0::2]
    f2 = feats[:, 1::2]
    # ⚠ `f2 > f1` only. An earlier `f2 > f1 * 1.05` rejected alki's strongest
    # unit by ONE hertz (F1 882, F2 925) -- open back vowels genuinely have
    # converging formants, so a ratio margin discards exactly the vowels this
    # audit is looking for.
    good = ((f1 > 200) & (f1 < 1200) & (f2 > 500) & (f2 < 3000)
            & (f2 > f1)).all(1)
    print(f"  {good.sum():,} pass the track-plausibility gate "
          f"({100.0*good.sum()/max(len(uids),1):.1f}%) -- "
          f"{(~good).sum():,} rejected as tracker failures")
    uids, feats = uids[good], feats[good]

    key = np.array([meta[int(u)][1] + ("1" if meta[int(u)][2] else "0")
                    for u in uids])
    models, idx = {}, {}
    for k in sorted(set(key)):
        sel = key == k
        idx[k] = sel
        if sel.sum() >= 40:
            m = fit(feats[sel])
            if m:
                models[k] = m
    keys = sorted(models)
    print(f"  {len(keys)} (phone, half) models fit "
          f"[{', '.join(keys[:8])}...]")

    ll = np.full((len(uids), len(keys)), -np.inf, np.float64)
    for j, k in enumerate(keys):
        ll[:, j] = loglik(feats.astype(np.float64), models[k])
    kpos = {k: j for j, k in enumerate(keys)}
    own = np.array([kpos.get(k, -1) for k in key])
    have = own >= 0
    own_ll = np.where(have, ll[np.arange(len(uids)), np.clip(own, 0, None)],
                      np.nan)
    tmp = ll.copy()
    tmp[np.arange(len(uids)), np.clip(own, 0, None)] = -np.inf
    alt = tmp.argmax(1)
    margin = tmp.max(1) - own_ll

    # ⚠⚠ THE MARGIN IS CALIBRATED; THE DIRECTION IS NOT, ON ITS OWN.
    # Log-likelihood carries a -0.5*logdet term, so a model with a wide
    # covariance scores everything mediocre-but-not-terrible and can come
    # first for any outlier whatever it actually sounds like. Measured: `ae0`
    # was the best alternative 17.8x more often than its share of the corpus,
    # and the widest models took nearly all the wins while the narrowest
    # (`ix0`, `n0`, `w0`) were chosen essentially never.
    #
    # Mahalanobis distance drops the logdet term, so it cannot give a wide
    # model that free ride. The two rankings agree on only ~56% of flagged
    # units, so a direction is reported ONLY where both agree. The margin
    # itself stays as-is -- it is what the ceiling and anti controls
    # calibrate, and both run through this same path.
    d2 = np.column_stack([
        np.einsum("ij,jk,ik->i", feats.astype(np.float64) - models[k][0],
                  models[k][1], feats.astype(np.float64) - models[k][0])
        for k in keys])
    d2m = d2.copy()
    d2m[np.arange(len(uids)), np.clip(own, 0, None)] = np.inf
    alt_m = d2m.argmin(1)
    firm = alt == alt_m

    # ---- CONTROLS, printed before anything else ----
    wcount = Counter()
    spans = {}
    for stem in jobs:
        seq = [(x, y, t.strip().lower())
               for x, y, t in src.tiers(stem).get("words", [])
               if t.strip() and t.strip().lower() not in ("sil", "sp", "spn")]
        spans[stem] = seq
        for _x, _y, w in seq:
            wcount[w] += 1
    word_of = {}
    for u in meta:
        stem = meta[u][0]
        w0 = src.where(u)
        if not w0:
            continue
        tm = w0[1] / 1000.0 + int(src.dur[u]) / 2000.0
        for x, y, w in spans.get(stem, ()):
            if x <= tm < y:
                word_of[u] = w
                break

    common = np.array([wcount.get(word_of.get(int(u), ""), 0) >= 21
                       for u in uids]) & have
    thr = float(np.quantile(margin[common], 1.0 - a.fpr))
    print(f"\n  CONTROLS")
    print(f"    ceiling   {common.sum():,} units from words seen >=21x; "
          f"threshold set to their {100*(1-a.fpr):.0f}th pct margin = "
          f"{thr:.2f}")
    print(f"    identity  flagged {100.0*(margin[common] > thr).mean():.2f}% "
          f"(must equal {100*a.fpr:.0f}% by construction)")

    for src_lab, as_lab in (("ay1", "iy1"), ("ay0", "iy0"),
                            ("iy1", "ay1"), ("uw1", "iy1")):
        if src_lab not in kpos or as_lab not in kpos:
            continue
        sel = (key == src_lab) & have
        if sel.sum() < 20:
            continue
        t2 = ll[sel].copy()
        t2[:, kpos[as_lab]] = -np.inf
        m2 = t2.max(1) - ll[sel][:, kpos[as_lab]]
        print(f"    anti      {sel.sum():>5} real /{src_lab}/ units scored AS "
              f"/{as_lab}/ -> {100.0*(m2 > thr).mean():5.1f}% caught")

    flag = have & (margin > thr)
    print(f"    direction {100.0*firm[flag].mean():.1f}% of flagged units "
          f"get the same best-fit from likelihood and from width-free "
          f"Mahalanobis; only those are reported")
    print(f"\n  {flag.sum():,} of {have.sum():,} units flagged "
          f"({100.0*flag.sum()/have.sum():.2f}%), against a "
          f"{100*a.fpr:.0f}% false-positive floor")

    # the case we already know the answer to, by ear
    print(f"\n  THE KNOWN CASE -- 'keep' is built from these:")
    for u in (331628, 338327, 338328, 338329, 338330, 47495):
        w = np.where(uids == u)[0]
        if not len(w):
            print(f"    uid {u:>7}  (not a modelled sonorant)")
            continue
        i = w[0]
        print(f"    uid {u:>7}  label {key[i]:<4} best-fit {keys[alt[i]]:<4} "
              f"margin {margin[i]:>7.2f}  "
              f"{'⛔ FLAGGED' if margin[i] > thr else 'ok'}  "
              f"word={word_of.get(u, '?')}")

    # ⚠ A flag says "the audio is not where this label usually sits". VOWEL
    # REDUCTION does that legitimately -- an unstressed `per` or `dee` really
    # is off-centre, and gating it would throw away good audio. A wrong
    # PRONUNCIATION does something different: it lands coherently on another
    # FULL vowel. Splitting on the best-fit label separates the two, and only
    # the substitution column is actionable.
    # ⚠⚠ ONLY VOWELS ARE ADMISSIBLE HERE. An F1/F2 Gaussian models a steady
    # vowel well and a liquid, nasal or glide badly -- those are transitions
    # whose formants belong mostly to the neighbour, so the audit reports
    # `l->ae` and `ng->n` at high rates on perfectly good audio. Restricting
    # to vowel->vowel is the difference between a finding and a scatter plot.
    #
    # ⚠ Reduced vowels are excluded on the same principle as before: an
    # unstressed `per` legitimately sits off-centre, and that is not a defect.
    REDUCED = {"ax", "ix", "ah", "ih", "er"}
    FULL = set("aa ae ao aw ay eh ey iy ow oy uh uw".split())
    per_word = defaultdict(lambda: [0, 0, 0, Counter()])
    for i, u in enumerate(uids):
        if not have[i]:
            continue
        w = word_of.get(int(u))
        if not w:
            continue
        per_word[w][1] += 1
        if not flag[i]:
            continue
        per_word[w][0] += 1
        tgt, mine = keys[alt[i]][:-1], key[i][:-1]
        if firm[i] and tgt in FULL and mine in FULL and tgt not in REDUCED:
            per_word[w][2] += 1
            per_word[w][3][f"{mine}->{tgt}"] += 1

    rank = sorted(((s / max(n, 1), f, s, n, w)
                   for w, (f, n, s, _c) in per_word.items()
                   if n >= 4 and s >= 3), reverse=True)
    print(f"\n  WORDS THE AUDIO CONTRADICTS -- SUBSTITUTIONS ONLY, reduction "
          f"excluded\n  (sub-rate, subs/flagged/modelled, occurrences, "
          f"commonest swap):")
    for r, f, s, n, w in rank[:a.report]:
        swap = ", ".join(f"{k} x{v}" for k, v
                         in per_word[w][3].most_common(2))
        print(f"    {100*r:5.1f}%  {s:>3}/{f:>3}/{n:<3} x{wcount.get(w,0):<4} "
              f"{w:<16} {swap}")

    # ⭐ THE ACTIONABLE LIST. A high substitution rate on a COMMON word is
    # usually her vowel space, not an error -- `off` reads ao->aa 19 times
    # because of the cot-caught merger, and `out` reads aw->ae because her
    # /aw/ onset is fronted. Those are the voice. The dangerous case is the
    # RARE word: the FE had no corroboration, nobody would notice, and with
    # 190 distinct recordings one instance is enough to be selected, because
    # nothing competes for its context. alki is the proof.
    # ⚠ A rare word cannot clear a "3 or more substitutions" bar -- `alki`
    # contributes exactly TWO modelled units and both are wrong, which is the
    # strongest evidence in the corpus and was invisible under that filter.
    # For rare words the right statistic is the MARGIN on the worst unit, not
    # a count, so this section rebuilds the ranking on its own terms.
    rare_w = defaultdict(lambda: [0, 0, 0.0, Counter()])
    for i, u in enumerate(uids):
        if not have[i]:
            continue
        w = word_of.get(int(u))
        if not w or wcount.get(w, 99) > 2:
            continue
        mine, tgt = key[i][:-1], keys[alt[i]][:-1]
        if mine not in FULL:
            continue
        rare_w[w][1] += 1
        if flag[i] and firm[i] and tgt in FULL:
            rare_w[w][0] += 1
            rare_w[w][2] = max(rare_w[w][2], float(margin[i]))
            rare_w[w][3][f"{mine}->{tgt}"] += 1
    # ⛔⛔ A LIST OF FLAGGED RARE WORDS IS NOT A LIST OF FINDINGS.
    # At a 5% per-unit false-positive rate a rare word with 4 modelled vowels
    # has a 1 - 0.95^4 = 18.5% chance of showing a flag with nothing wrong,
    # so several HUNDRED rare-word units produce dozens of "hits" by
    # arithmetic alone. The count is uninformative; only how far out on the
    # null a unit sits can separate signal from noise.
    #
    # The null is the ceiling arm -- common-word units, scored through this
    # identical path. p is that empirical tail, and the Bonferroni bar is set
    # by how many rare-word units were actually tested.
    null = np.sort(margin[common])
    n_tested = sum(v[1] for v in rare_w.values())
    bar = 0.05 / max(n_tested, 1)

    def pval(m):
        return max(1.0 - np.searchsorted(null, m) / len(null),
                   1.0 / len(null))

    rr = sorted(((v[2], v[0], v[1], w) for w, v in rare_w.items() if v[0]),
                reverse=True)
    print(f"\n  ⭐ RARE WORDS (<=2 occurrences) THE AUDIO CONTRADICTS")
    print(f"     null = {len(null):,} ceiling units; {n_tested:,} rare-word "
          f"vowels tested, so a finding needs p < {bar:.2e} (Bonferroni)")
    print(f"     ⚠ {len(rr)} words show >=1 flag, but "
          f"{a.fpr*n_tested:.0f} flags are expected by chance -- "
          f"the LIST is noise, the survivors are not\n")
    surv = 0
    for mx, s, n, w in rr[:a.report]:
        p = pval(mx)
        swap = ", ".join(f"{k} x{v}" for k, v
                         in rare_w[w][3].most_common(2))
        hit = p < bar
        surv += hit
        print(f"    {'⭐' if hit else '  '} margin {mx:>6.1f}  p={p:.1e}  "
              f"{s}/{n} vowels  {w:<15} {swap}")
    print(f"\n    {surv} of the top {min(len(rr), a.report)} clear the bar.")

    with open(a.tsv, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("word\toccurrences\tmodelled\tflagged\tsubs\tsub_rate"
                 "\tswaps\n")
        for r, f, s, n, w in rank:
            sw = ";".join(f"{k}={v}" for k, v in per_word[w][3].most_common())
            fh.write(f"{w}\t{wcount.get(w,0)}\t{n}\t{f}\t{s}\t{r:.4f}\t{sw}\n")
    print(f"\n  wrote {a.tsv}")


if __name__ == "__main__":
    main()
