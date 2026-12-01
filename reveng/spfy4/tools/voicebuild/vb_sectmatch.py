#!/usr/bin/env python3
"""Pick WHICH zone section of a product a CRS recording speaks.

Donna's product text is fully in hand (289/304 join a product_id, all 427 of
which are cached), but a recording speaks ONE SECTION of a product. Handing the
whole product to the front end would label the audio with words it does not
contain -- the failure that destroyed the jillrt build -- so the section has to
be chosen, and only ~47 of hers were ever chosen by hand.

Whisper selects the section; it never supplies the text. The text that goes
downstream is the verified product's own, which keeps the standing rule intact:
a discriminator and a labelling aid, never engine input. This is also the case
ASR can do -- content matching cannot separate successive issuances of the SAME
product, but sections within a product are different content.

⚠ VALIDATE BEFORE USING. 153 hand-resolved decisions carry the answer (`span`,
and `k` as its index), so accuracy is measurable rather than assumed, and the
granularity question -- whole section vs single period -- is settled by
measurement instead of by guessing which the reviewer meant.

    python vb_sectmatch.py --validate
    python vb_sectmatch.py --validate --granularity period
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, DECISIONS, IEM_CACHE, WHISPER  # noqa: E402
from wb_zone_cards import sections  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

WORD = re.compile(r"[a-z0-9]+")
NUMWORD = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fifteen": "15", "twenty": "20", "thirty": "30", "forty": "40",
    "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80",
    "ninety": "90", "hundred": "100",
}


def toks(s):
    """Lowercase word tokens, with spelled numbers folded to digits.

    The FE says "ten" for `10` and Whisper writes it either way, so leaving
    them distinct would penalise a correct section for the transcriber's
    formatting rather than for its content.
    """
    out = []
    for w in WORD.findall((s or "").lower()):
        out.append(NUMWORD.get(w, w))
    return out


def f1(a, b, idf=None):
    """Multiset F1, optionally IDF-weighted.

    ⚠ UNWEIGHTED THIS MEASURES GENRE, NOT IDENTITY. Every marine forecast says
    "winds 10 to 20 knots" and "waves 2 to 4 feet", so a transcript scored
    against an UNRELATED product still reached a median 0.591 against 0.817 for
    the true one -- 1.4x, with the gate admitting 59% of shuffled pairs. The
    same failure as the pooled agreement metric that had to be voided.
    What separates two sections of the same product is the rare material --
    "hamlin beach" against "mexico bay" -- so weight by IDF.
    """
    if not a or not b:
        return 0.0
    ca, cb = Counter(a), Counter(b)
    inter = ca & cb
    if not inter:
        return 0.0
    if idf is None:
        common = sum(inter.values())
        p, r = common / len(b), common / len(a)
    else:
        def w(c):
            return sum(idf.get(t, idf["__default__"]) * n
                       for t, n in c.items()) or 1e-9
        wc = w(inter)
        p, r = wc / w(cb), wc / w(ca)
    return 2 * p * r / (p + r) if (p + r) else 0.0


def order_ratio(a, b):
    """Longest-common-subsequence ratio -- is the material in the right ORDER?

    A section and an unrelated section of the same product share vocabulary but
    not sequence, so this separates what a bag of words cannot.
    """
    import difflib
    if not a or not b:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return 2.0 * sum(bl.size for bl in sm.get_matching_blocks()) / (len(a) + len(b))


def build_idf(all_texts):
    """token -> log(N / df), over the candidate texts actually in play."""
    import math
    df = Counter()
    n = 0
    for t in all_texts:
        n += 1
        for tok in set(toks(t)):
            df[tok] += 1
    idf = {t: math.log(1.0 + n / (1.0 + d)) for t, d in df.items()}
    idf["__default__"] = math.log(1.0 + n)
    return idf


def iem_index():
    """{product_id: body} from the cached /api/1/nwstext/ responses."""
    con = sqlite3.connect(f"file:{IEM_CACHE}?mode=ro", uri=True)
    out = {}
    for url, body in con.execute("SELECT url, body FROM cache "
                                 "WHERE url LIKE '%/nwstext/%'"):
        out[url.rsplit("/", 1)[-1]] = body or ""
    con.close()
    return out


def candidates(body, granularity):
    """[(label, text)] -- the units a recording might have spoken.

    ⚠ The ZONE HEADER is part of the utterance, not metadata. The transcript
    of a marine forecast opens "open lake forecast for the niagara river to
    hamlin beach beyond five miles from shore", which is the section's own
    name line. Dropping it would both weaken the match and, worse, hand the
    front end a text missing the first seconds of the audio -- units cut from
    that stretch would carry labels from the wrong words.
    """
    secs = sections(body)
    out = []
    for i, (names, periods) in enumerate(secs):
        head = ". ".join(n for n in names if n)
        # ⚠ THE PERIOD LABEL IS SPOKEN. `.OVERNIGHT...` is read as "Overnight"
        # -- without the "dot", which is formatting, but the WORD is there:
        # her transcript runs "...from shore OVERNIGHT southwest winds...".
        # Joining only the period BODIES dropped one real word per period from
        # the text the front end would be given.
        body_txt = " ".join(f"{k.capitalize()}. {v}" if k else v
                            for k, v in periods.items())
        whole = (head + ". " + body_txt).strip() if head else body_txt
        if granularity in ("section", "both") and whole.strip():
            out.append((f"s{i}", whole))
        if granularity in ("period", "both"):
            for pname, ptext in periods.items():
                if ptext.strip():
                    out.append((f"s{i}.{pname}", ptext))
    return out


def whisper_text(office, timestamp, stem):
    d = Path(WHISPER) / office
    if not d.is_dir():
        return None
    for cand in (f"{timestamp}_{stem}.json", f"{timestamp}_{stem.lower()}.json",
                 f"{timestamp}_{stem.upper()}.json"):
        p = d / cand
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))["text"]
            except (ValueError, KeyError):
                return None
    for p in d.glob(f"{timestamp}_*.json"):
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if (j.get("stem") or "").lower() == stem.lower():
            return j.get("text")
    return None


def choose(heard, cands, idf=None, mode="idf+order"):
    """(label, text, score, margin) for the best-matching candidate."""
    ht = toks(heard)
    scored = []
    for lab, t in cands:
        tt = toks(t)
        if mode == "plain":
            sc = f1(tt, ht)
        elif mode == "idf":
            sc = f1(tt, ht, idf)
        elif mode == "order":
            sc = order_ratio(tt, ht)
        else:
            sc = 0.5 * f1(tt, ht, idf) + 0.5 * order_ratio(tt, ht)
        scored.append((sc, lab, t))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return None
    best = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    return (best[1], best[2], best[0], best[0] - second)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--granularity", default="both",
                    choices=("section", "period", "both"))
    ap.add_argument("--min-score", type=float, default=0.55)
    ap.add_argument("--min-margin", type=float, default=0.05)
    ap.add_argument("--mode", default="idf+order",
                    choices=("plain", "idf", "order", "idf+order"))
    a = ap.parse_args()

    iem = iem_index()
    print(f"{len(iem):,} cached product texts")

    if a.validate:
        # ⚠ NOT scored against the reviewers' `span`. That field is not the
        # chosen section: two recordings of DIFFERENT zones (Hamlin Beach and
        # Mexico Bay) carry the identical span, and it scores 0.207 against
        # what was actually heard. The hand review resolved WHICH PRODUCT, not
        # which section, so there is no hand ground truth here and treating it
        # as one reported 0% for a matcher that is in fact working.
        #
        # The control instead is a SHUFFLE: score each transcript against
        # ANOTHER recording's product. A matcher that cannot tell those apart
        # is not selecting anything, and unlike the span test this one can
        # fail for the right reason.
        import numpy as np
        dec = json.loads(Path(DECISIONS).read_text(encoding="utf-8"))
        res = [(k, v) for k, v in dec.items() if v.get("resolved")]
        print(f"{len(res):,} resolved decisions\n")
        for gran in (("section", "period")
                     if a.granularity == "both" else (a.granularity,)):
            rows = []
            for _digest, v in res:
                pids = v.get("pids") or []
                body = next((iem[p] for p in pids if p in iem), None)
                heard = whisper_text(v["office"], v["timestamp"], v["stem"])
                if not body or not heard:
                    continue
                rows.append((heard, body))
            cand_cache = [candidates(b, gran) for _h, b in rows]
            idf = build_idf([t for cs in cand_cache for _l, t in cs])
            true_s, true_m, shuf_s, shuf_m = [], [], [], []
            for i, (heard, _body) in enumerate(rows):
                p = choose(heard, cand_cache[i], idf, a.mode)
                if p:
                    true_s.append(p[2])
                    true_m.append(p[3])
                q = choose(heard, cand_cache[(i + 1) % len(rows)], idf, a.mode)
                if q:
                    shuf_s.append(q[2])
                    shuf_m.append(q[3])
            if not true_s:
                continue
            t, m, s = np.array(true_s), np.array(true_m), np.array(shuf_s)
            sm = np.array(shuf_m)
            kept = int(np.sum((t >= a.min_score) & (m >= a.min_margin)))
            print(f"  granularity {gran}  n={t.size}")
            print(f"    TRUE  best score  median {np.median(t):.3f}  "
                  f"p10 {np.percentile(t,10):.3f}")
            print(f"    SHUF  best score  median {np.median(s):.3f}  "
                  f"p90 {np.percentile(s,90):.3f}   <- control")
            print(f"    margin over 2nd   median {np.median(m):.3f}")
            print(f"    separation: {np.median(t)/max(np.median(s),1e-9):.1f}x"
                  f"   true>=p90(shuf): "
                  f"{100.0*np.mean(t >= np.percentile(s,90)):.1f}%")
            print(f"    gate (score>={a.min_score}, margin>={a.min_margin}): "
                  f"keeps {kept}/{t.size} ({100.0*kept/t.size:.1f}%), "
                  f"shuffled would pass "
                  f"{100.0*np.mean((s >= a.min_score) & (sm >= a.min_margin)):.1f}%")
            # The gate must be chosen, not assumed. Sweep it with the SAME
            # rule applied to the shuffled arm -- a threshold that lets an
            # unrelated product through is admitting mislabelled audio.
            print(f"    {'score':>6s} {'margin':>7s} {'kept':>7s} "
                  f"{'SHUF pass':>10s}")
            for ms in (0.55, 0.65, 0.70, 0.75, 0.80):
                for mg in (0.10, 0.20, 0.30):
                    k2 = np.mean((t >= ms) & (m >= mg))
                    f2 = np.mean((s >= ms) & (sm >= mg))
                    if k2 > 0.05:
                        print(f"    {ms:6.2f} {mg:7.2f} {100*k2:6.1f}% "
                              f"{100*f2:9.1f}%")
            print()
        return 0

    print("run with --validate first; the matcher is not trusted until it is "
          "measured against the hand decisions", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
