"""Controlled S3-vs-S4 unit comparison. Read this before trusting unit_pairs.

The flat table unit_pairs.py prints compares two populations that are NOT
sampled the same way:

    theirs = units this pipeline could RECOVER from a reference recording —
             loud enough to clear the RMS gate, periodic enough to reach
             NCC 0.95. Sonorants, stressed vowels, steady state.
    ours   = EVERY unit in our render, including silence, closures and
             unvoiced stops.

So `f0_start theirs 115 vs ours 80` is very close to a restatement of the
gate. `f0_start` is stored as 0 for unvoiced units, so a population with
fewer unvoiced units has a higher mean by construction, engines aside. That
exact mistake produced the retracted "S4 prefers higher-F0 units" claim
(reveng/spfy4/RESUME_2026_08_05.md §6); this module exists so it is not made
a third time.

Two controls, both needed:

  1. SELF-CONTROL baseline. `unit_pairs.py --selfctl` pushes our OWN render
     through the identical probe pipeline. Comparing theirs against
     `ours_rec` puts both sides behind the same gate. The gap between
     `ours_rec` and `ours` IS the pipeline's bias, measured rather than
     assumed.
  2. PHONE MATCHING. Even behind the same gate the phone MIX differs. Each
     field is re-tested against a null built by resampling the baseline to
     the reference's own phone_center histogram, so "S4 used more vowels"
     cannot masquerade as "S4 picks higher-F0 units".

A field is only reported as real if it survives BOTH, plus Bonferroni.

    python unit_strat.py
"""
import json
from collections import Counter
from pathlib import Path

import numpy as np
from scipy import stats

import vin_units as vu

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
POPS = Path(r"/home/wags/ctmp/nws_direct/populations.json")
FIELDS = ["dur_like", "phone_center", "f0_start", "f0_end", "f0_mid",
          "f0_ctx", "flag_b", "context_cost", "sp_syl_in_phrase",
          "sp_syl_type", "sp_word_in_phrase", "sp_syl_in_word"]
NBOOT = 4000
RNG = np.random.default_rng(11)


def phone_matched_null(units, base, ref, field, nboot=NBOOT):
    """Resample `base` to `ref`'s phone histogram; -> (null means, coverage).

    Draws with replacement, per phone, in the proportions the reference
    actually shows. Phones absent from the baseline cannot be matched and are
    reported as lost coverage rather than silently dropped.
    """
    want = Counter(units["phone_center"][ref].tolist())
    pool = {}
    for p in want:
        idx = base[units["phone_center"][base] == p]
        if len(idx):
            pool[p] = units[field][idx].astype(float)
    have = sum(want[p] for p in pool)
    if not pool or have < 20:
        return None, 0.0
    phones = list(pool)
    counts = np.array([want[p] for p in phones])
    draws = np.empty((nboot, int(counts.sum())), dtype=float)
    off = 0
    for p, c in zip(phones, counts):
        v = pool[p]
        draws[:, off:off + c] = v[RNG.integers(0, len(v), size=(nboot, c))]
        off += c
    return draws.mean(axis=1), have / max(1, len(ref))


def sign_test_within_phone(units, base, ref, field, min_n=8):
    """Per-phone median comparison + binomial sign test over phones."""
    up, dn = 0, 0
    for p in set(units["phone_center"][ref].tolist()):
        a = units[field][ref[units["phone_center"][ref] == p]].astype(float)
        b = units[field][base[units["phone_center"][base] == p]].astype(float)
        if len(a) < min_n or len(b) < min_n:
            continue
        if np.median(a) > np.median(b):
            up += 1
        elif np.median(a) < np.median(b):
            dn += 1
    n = up + dn
    if n < 4:
        return up, dn, None
    return up, dn, stats.binomtest(up, n, 0.5).pvalue


def report(units, label, ref, base, base_name, ours_all):
    print(f"\n=== {label}: theirs (n={len(ref)}) vs {base_name} "
          f"(n={len(base)}) ===")

    for nm, arr in (("theirs", ref), (base_name, base), ("ours_all", ours_all)):
        if not len(arr):
            continue
        f0 = units["f0_start"][arr]
        print(f"   {nm:9s} unvoiced (f0_start==0): "
              f"{100.0*float((f0 == 0).mean()):5.1f}%   "
              f"distinct phones {len(set(units['phone_center'][arr].tolist()))}")
    if len(base) < 30:
        print("   baseline too small for a controlled test")
        return

    print(f"\n{'field':20s} {'theirs':>8s} {'base':>8s} {'diff':>8s} "
          f"{'null 95%':>17s} {'p':>9s} {'sign':>9s}")
    print("-" * 86)
    res = []
    for f in FIELDS:
        a = units[f][ref].astype(float)
        null, cov = phone_matched_null(units, base, ref, f)
        if null is None:
            continue
        obs = a.mean()
        lo, hi = np.percentile(null, [2.5, 97.5])
        # two-sided empirical p, +1 smoothing so p is never exactly 0
        k = min((null >= obs).sum(), (null <= obs).sum())
        pv = min(1.0, 2.0 * (k + 1) / (len(null) + 1))
        up, dn, sp = sign_test_within_phone(units, base, ref, f)
        res.append((pv, f, obs, null.mean(), sp, up, dn))
        print(f"{f:20s} {obs:8.2f} {null.mean():8.2f} "
              f"{obs-null.mean():8.2f} {lo:8.2f}..{hi:<7.2f} "
              f"{pv:9.4f} {up:3d}u/{dn:<3d}d")

    bonf = 0.05 / max(1, len(res))
    print(f"\nBonferroni for {len(res)} fields: {bonf:.5f}")
    kept = []
    for pv, f, obs, nm_, sp, up, dn in sorted(res):
        if pv >= bonf:
            continue
        agree = sp is not None and sp < 0.05 and (
            (obs > nm_ and up > dn) or (obs < nm_ and dn > up))
        kept.append((f, obs, nm_, agree, sp, up, dn))
        print(f"   {'SURVIVES ' if agree else 'partial  '}{f:18s} "
              f"theirs {obs:7.2f} vs phone-matched {nm_:7.2f} "
              f"({obs-nm_:+.2f}), p={pv:.4f}, "
              f"sign {up}u/{dn}d "
              f"p={'n/a' if sp is None else f'{sp:.3f}'}")
    if not kept:
        print("   nothing survives the phone-matched null")
    elif not any(k[3] for k in kept):
        print("\n   NOTE: everything above failed the within-phone sign test,\n"
              "   i.e. the pooled shift is not reproduced phone by phone.\n"
              "   That is the signature of residual composition bias, not a\n"
              "   selection difference.")
    return kept


def main():
    if not POPS.exists():
        raise SystemExit(f"{POPS} missing — run unit_pairs.py --selfctl first")
    pops = json.loads(POPS.read_text(encoding="utf-8"))
    units, _ = vu.load_units(TOM / "tom.vin")

    hits, tot = pops.get("self_accuracy", [0, 0])
    if tot:
        print(f"pipeline recovery accuracy on OUR OWN render: {hits}/{tot} "
              f"({100.0*hits/tot:.1f}%)")
        print("   Every agreement figure has to be read against this ceiling:\n"
              "   the pipeline cannot identify S4's unit more reliably than\n"
              "   it identifies our own, where the answer is known.")

    # ---- BIAS NULL -------------------------------------------------------
    # Run the identical test where the answer is known to be NOTHING: our own
    # RECOVERED units against our own FULL unit list. Same engine, same
    # render, same text — any field that moves here is measuring the recovery
    # gate, not a selection difference. Whatever survives this is the true
    # noise floor, and a field only counts against S4 if it clears it.
    print("\n" + "=" * 70)
    print("BIAS NULL — ours_rec vs ours_all. Same engine both sides.")
    print("Anything 'surviving' below is pipeline bias and disqualifies the")
    print("same field in the S4 comparison above.")
    print("=" * 70)
    null_hits = {}
    for label in pops["ours"]:
        rec = np.array(pops.get("ours_rec", {}).get(label, []), dtype=int)
        alll = np.array(pops["ours"][label], dtype=int)
        if len(rec) < 30 or len(alll) < 30:
            continue
        kept = report(units, f"NULL/{label}", rec, alll, "ours_all", alll)
        null_hits[label] = {k[0] for k in (kept or [])}

    print("\n" + "=" * 70)
    for label, bad in null_hits.items():
        print(f"{label}: fields disqualified by the null -> "
              f"{', '.join(sorted(bad)) if bad else '(none)'}")
    print("=" * 70)

    for label, ref_l in pops["theirs"].items():
        ref = np.array(ref_l, dtype=int)
        ours_all = np.array(pops["ours"].get(label, []), dtype=int)
        rec = np.array(pops.get("ours_rec", {}).get(label, []), dtype=int)
        if len(ref) < 30:
            print(f"\n=== {label}: only {len(ref)} recovered units, skipping")
            continue
        if len(rec) >= 30:
            report(units, label, ref, rec, "ours_rec", ours_all)
        else:
            print(f"\n=== {label}: no self-control population "
                  f"({len(rec)}); falling back to the RAW baseline, which is "
                  f"gate-confounded — treat as indicative only")
            report(units, label, ref, ours_all, "ours_all", ours_all)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
