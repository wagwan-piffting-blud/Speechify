#!/usr/bin/env python3
"""Match a Whisper transcript to the IEM product it speaks, via NUMBERS.

The idea (user's): Whisper almost never gets digits wrong, so if the ordered
number sequence in the transcript matches the ordered number sequence in a
candidate product, that candidate is very likely the one broadcast. Order
matters -- a forecast is a sequence of highs, lows, wind speeds and periods,
and the ORDER is as identifying as the values.

⚠ ASR IS A DISCRIMINATOR HERE, NEVER ENGINE INPUT. The chosen product's
verbatim IEM text remains the text. Whisper only votes on WHICH product.

ALIGNING THE TWO SIDES
----------------------
They cannot be processed identically -- one is ASR of speech, the other is
source text -- but they must end up measuring the same thing: the sequence of
numbers a listener would hear. So the product side is pushed through the same
transforms CRS applied before speaking it:

    strip_envelope()   drop WMO/PIL/UGC/VTEC/timestamp/title -- never spoken
    vip_dict digit rules   "530 AM" -> "5:30", so it yields [5,30] the way the
                       transcript will, instead of [530]

Without that second step the arms disagree on every time of day, and the
disagreement would look like a bad match rather than a units mismatch.

    python wb_match.py --controls     # measure separation. DO THIS FIRST.
"""
import argparse
import difflib
import json
import random
import re
import sys
from pathlib import Path
from paths import (REPO, TOOLS, HERE, DATA, SCRATCH, CRS, BUILD,  # noqa: F401
                   SYNTH_EXE, ensure)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

TOOLS = TOOLS
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "spfy4m"))

VALSET = SCRATCH / r"wb_valset.json"
from paths import WHISPER            # noqa: E402  -- sidecars live in DATA

UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
         "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
         "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
         "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
         "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90}
WORD_RE = re.compile(r"[a-z]+|\d+", re.I)


def numbers(text):
    """-> ordered list of ints, digits and spelled-out forms alike.

    'twenty five' -> [25], not [20, 5]: adjacent tens+unit is one number in
    speech. Anything over four digits is dropped -- those are years and zone
    codes that survive the envelope strip, and they add noise rather than
    identity.
    """
    toks = WORD_RE.findall(text.lower())
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        if t.isdigit():
            v = int(t)
            if v < 10000:
                out.append(v)
            i += 1
            continue
        if t in TENS:
            v = TENS[t]
            if i + 1 < len(toks) and toks[i + 1] in UNITS \
                    and 0 < UNITS[toks[i + 1]] < 10:
                v += UNITS[toks[i + 1]]
                i += 1
            out.append(v)
            i += 1
            continue
        if t in UNITS:
            out.append(UNITS[t])
            i += 1
            continue
        i += 1
    return out


def product_numbers(path):
    """Numbers as SPOKEN: envelope stripped, digit rules applied."""
    from spfy4m.vip_dict import broadcast_body
    from spfy4m import vip_dict as vd
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    body = broadcast_body(raw)
    body, _ = vd.apply(body)
    return numbers(body), body


def lcs_len(a, b):
    """Length of the longest common SUBSEQUENCE (order kept, gaps allowed)."""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(cur[j], prev[j + 1]))
        prev = cur
    return prev[-1]


def score(a, b):
    """CONTAINMENT: what fraction of the transcript's numbers appear, in
    order, somewhere in the product. 0..1, asymmetric on purpose.

    ⚠ This replaced difflib's symmetric ratio(), and the reason is structural
    rather than a search for a better-looking number. CRS speaks a FRACTION of
    a long product -- measured independently at a median 13.9x more characters
    in the product than in the broadcast piece, and visible here as river
    products carrying 116 numbers against a transcript's 6. ratio() is
    2*M/(len(a)+len(b)), so it charges the product for every number the
    transmitter did not read, and true pairs scored 0.05-0.23 purely from
    length. Containment asks the question actually being posed: is everything
    the recording said present, in sequence, in this product?

    The symmetric form is kept alongside in the report so the change is
    visible rather than silent.
    """
    if not a or not b:
        return 0.0
    return lcs_len(a, b) / len(a)


def ratio_sym(a, b):
    """The original symmetric metric, retained for comparison only."""
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


# Empirical pool of "numbers that appear in weather text", used to ask how
# easily a given product absorbs an ARBITRARY sequence of a given length.
_POOL = []
_NULL_CACHE = {}


def set_pool(nums):
    """Seed the null's number pool. Call once with a broad sample."""
    global _POOL
    _POOL = list(nums)
    _NULL_CACHE.clear()


def null_score(n, b, trials=12, seed=12345):
    """Mean containment of a RANDOM sequence of length `n` against product `b`.

    ⚠ An earlier attempt shuffled the TRANSCRIPT instead. That was wrong and
    it showed: it took the decidable set from 16/17 down to 12/17. Shuffling
    preserves the multiset of values, and a 1400-number zone forecast contains
    essentially any permutation of a 14-number bag as a subsequence, so the
    "null" scored as high as the truth and subtracted the signal away.

    The bias that actually needs correcting is a property of the PRODUCT, not
    of the transcript's order: long products match anything. So the null varies
    the transcript -- random draws from the empirical pool, same length -- and
    leaves the product alone. That measures exactly "how easily does this
    candidate absorb a sequence of this length", which is the confound.

    Cached on (n, CONTENT of the product): the null does not depend on WHICH
    transcript, only on its length, so it is computed once per (length,
    candidate).

    ⚠ The key was originally (n, id(b), trials) and that was a correctness bug,
    not just a slow path. `b` is a freshly built list on every call, so the
    cache never hit -- and worse, CPython recycles id()s once a temporary is
    collected, so two different products could collide and one would silently
    receive the other's null. Keyed on content, it is both correct and actually
    warm.
    """
    if not _POOL or n <= 0 or not b:
        return 0.0
    key = (n, hash(tuple(b)), len(b), trials)
    if key in _NULL_CACHE:
        return _NULL_CACHE[key]
    rnd = random.Random(seed + n)
    tot = 0.0
    for _ in range(trials):
        x = [rnd.choice(_POOL) for _ in range(n)]
        tot += lcs_len(x, b) / n
    val = tot / trials
    _NULL_CACHE[key] = val
    return val


def adjusted(a, b, trials=12):
    """Containment above chance. This is the metric to rank candidates by."""
    return score(a, b) - null_score(len(a), b, trials)


def sidecar_for(audio):
    a = Path(audio)
    return WHISPER / a.parent.name / (a.stem + ".json")


def controls():
    data = json.loads(VALSET.read_text(encoding="utf-8"))
    forced = data["forced"]

    # Seed the null from a broad sample of real product numbers, so "a random
    # sequence" means random WEATHER numbers rather than uniform integers --
    # 20, 30 and 40 are common and 873 is not, and the null must know that or
    # it will understate how easily a product absorbs a plausible sequence.
    pool = []
    for r in data["all"][:120]:
        try:
            pn, _ = product_numbers(r["text_path"])
        except OSError:
            continue
        pool.extend(pn)
    set_pool(pool)
    print(f"null pool: {len(pool)} numbers from 120 products, "
          f"{len(set(pool))} distinct")

    rows = []
    for r in forced:
        sc = sidecar_for(r["audio"])
        if not sc.is_file():
            continue
        tr = json.loads(sc.read_text(encoding="utf-8"))
        tn = numbers(tr["text"])
        pn, _body = product_numbers(r["text_path"])
        decoys, decoys_sym, decoys_adj = [], [], []
        for d in r.get("decoys", []):
            dn, _ = product_numbers(d)
            decoys.append(score(tn, dn))
            decoys_sym.append(ratio_sym(tn, dn))
            decoys_adj.append(adjusted(tn, dn))
        rows.append({"stem": r["stem"], "office": r["office"],
                     "n_tr": len(tn), "n_pr": len(pn),
                     "n_distinct": len(set(tn)),
                     "true": score(tn, pn), "decoys": decoys,
                     "true_sym": ratio_sym(tn, pn), "decoys_sym": decoys_sym,
                     "true_adj": adjusted(tn, pn), "decoys_adj": decoys_adj,
                     "tr_nums": tn[:12], "pr_nums": pn[:12]})

    MIN_DISTINCT = 4     # below this the transcript carries no identity

    print(f"{len(rows)} forced pairs with a transcript")
    print(f"  DECIDABLE = at least {MIN_DISTINCT} DISTINCT numbers heard\n")
    print(f"  {'stem':13s} {'#tr':>4s} {'#dis':>4s} {'#pr':>4s} "
          f"{'TRUE':>6s} {'decoy':>6s} {'margin':>7s}  dec  verdict")

    def summarise(subset, label, key_t="true", key_d="decoys"):
        wins = ties = losses = 0
        margins, trues, bests = [], [], []
        for r in subset:
            if not r[key_d]:
                continue
            bd = max(r[key_d])
            m = r[key_t] - bd
            margins.append(m)
            bests.append(bd)
            trues.append(r[key_t])
            if m > 0:
                wins += 1
            elif m == 0:
                ties += 1
            else:
                losses += 1
        if not margins:
            print(f"  {label}: no pairs")
            return
        margins.sort()
        print(f"  {label}")
        print(f"    true beats every decoy : {wins}/{len(margins)}"
              f"   ties {ties}   LOSSES {losses}")
        print(f"    mean TRUE {sum(trues)/len(trues):.3f}   "
              f"mean best-DECOY {sum(bests)/len(bests):.3f}")
        print(f"    margin  median {margins[len(margins)//2]:+.3f}   "
              f"min {margins[0]:+.3f}   max {margins[-1]:+.3f}")

    for r in rows:
        bd = max(r["decoys_adj"]) if r["decoys_adj"] else float("nan")
        m = r["true_adj"] - bd if r["decoys_adj"] else float("nan")
        dec = "decidable" if r["n_distinct"] >= MIN_DISTINCT else "-- no info"
        print(f"  {r['stem']:13s} {r['n_tr']:4d} {r['n_distinct']:4d} "
              f"{r['n_pr']:4d} {r['true_adj']:6.3f} {bd:6.3f} {m:7.3f}  "
              f"{len(r['decoys']):3d}  {dec}")

    dec = [r for r in rows if r["n_distinct"] >= MIN_DISTINCT]
    und = [r for r in rows if r["n_distinct"] < MIN_DISTINCT]

    print("\nSEPARATION -- above-chance containment (the metric in use)")
    summarise(rows, "ALL forced pairs", "true_adj", "decoys_adj")
    summarise(dec, f"DECIDABLE only ({len(dec)} of {len(rows)})",
              "true_adj", "decoys_adj")

    print("\nSEPARATION -- raw containment, no chance correction")
    summarise(rows, "ALL forced pairs")
    summarise(dec, f"DECIDABLE only ({len(dec)} of {len(rows)})")

    print("\nSEPARATION -- symmetric ratio (the metric this first REPLACED)")
    summarise(rows, "ALL forced pairs", "true_sym", "decoys_sym")

    print("\nPRE-REGISTERED READING")
    print("  A metric that cannot separate a true pair from a same-office")
    print("  decoy is useless for disambiguation regardless of how high the")
    print("  true scores look -- a high score on BOTH means it is measuring")
    print("  'is this weather text'. The number that matters is the MARGIN.")

    if und:
        print(f"\n  {len(und)} of {len(rows)} are UNDECIDABLE by construction "
              f"-- fewer than {MIN_DISTINCT} distinct numbers heard.")
        print("  These are mostly HWO, whose only numbers are the template")
        print("  'Day 1 ... Days 2 through 7' -- identical in every HWO from")
        print("  every office on every date. Scoring 1.000 against the true")
        print("  product AND 1.000 against a decoy is the metric behaving")
        print("  correctly on text that carries no identity. They must stay")
        print("  ambiguous, not be resolved by a tie-break.")
        for r in und[:6]:
            print(f"    {r['stem']:13s} heard={r['tr_nums']}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--controls", action="store_true")
    a = ap.parse_args()
    if a.controls:
        return controls()
    print("pick --controls", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
