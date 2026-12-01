#!/usr/bin/env python3
"""Cross-check, for every hand-resolved pair, that we know what was SPOKEN.

Before any F0 or prosody number, three texts have to agree:

  RESOLVED   the issuance the reviewer identified by ear
  VIP        what vip_format makes of that issuance's spoken zones -- i.e.
             what we would feed the engine to build the comparison arm
  WHISPER    what the recording actually says

⚠ Whisper is used ONLY as a check here, never as engine input. Its job is to
catch the case where VIP text and audio are not the same speech -- wrong zone,
wrong extent, wrong issuance -- which no downstream metric would reveal.

A transmitter cut speaks one or more ZONES of a product, so the arm is built by
matching zones against the transcript and concatenating them in the order they
are heard. If the reconstruction is wrong, agreement collapses, and that is the
point: the gate rejects the pair rather than measuring it.

⭐ THE THRESHOLD IS CALIBRATED, NOT CHOSEN. Every pair is also scored against a
DELIBERATELY WRONG product from the same office. If correct and wrong pairs do
not separate, the check is decorative and is reported as such.

    python wb_text_verify.py            # all resolved pairs
    python wb_text_verify.py --voice tom
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import DECISIONS, REVIEW, DATA            # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

OUT = DATA / "wayback_verified_pairs.json"
WORD = re.compile(r"[a-z0-9]+")


def toks(s):
    return WORD.findall(s.lower())


def agreement(a_toks, b_toks):
    """Symmetric bag agreement, 0..1. Robust to ASR word-order slips.

    ⚠⚠ THIS IS NOT A VALID GATE ON ITS OWN, measured 2026-08-13. Scored against
    a wrong-product control it INVERTED: correct pairs median 0.244, wrong
    pairs 0.393, separation -0.149. The reason is circularity --
    `spoken_text()` picks zones to maximise match with the transcript, so
    agreement with that same transcript is not independent evidence, and a
    wrong product with more zones simply offers more to cherry-pick from.
    Retained as a REPORTED diagnostic, never as the accept/reject criterion.
    """
    if not a_toks or not b_toks:
        return 0.0
    ca, cb = Counter(a_toks), Counter(b_toks)
    shared = sum((ca & cb).values())
    return 2.0 * shared / (len(a_toks) + len(b_toks))


def duration_fit(n_words, seconds, wps):
    """|log| ratio of predicted to actual duration. 0 is perfect.

    ⭐ THE GATE THE WORD OVERLAP COULD NOT BE. Zone selection maximises word
    agreement, so word agreement is circular -- but nothing in the
    reconstruction optimises DURATION. If the rebuilt text is the speech in
    this recording, its length must predict how long the recording runs; if we
    assembled the wrong zones, or too many, or too few, the prediction misses
    and no amount of clever selection hides it.

    Reported as log-ratio so "twice too long" and "half as long" are equally
    far from zero rather than one being flattered.
    """
    import math
    if n_words <= 0 or not seconds or seconds <= 0:
        return float("inf")
    return abs(math.log((n_words / wps) / seconds))


def section_text(names, per):
    """The spoken form of one zone section: its name, then its periods."""
    parts = []
    if names:
        parts.append(names[0] + ".")
    for label, body in per.items():
        parts.append(f"{label}... {body}")
    return " ".join(parts)


def align_section(heard, sec_toks):
    """(coverage, position) of this section within the transcript.

    A real alignment, not a bag count. SequenceMatcher finds the matching
    blocks between the section and the transcript, so `coverage` is the
    fraction of the section's words that appear IN ORDER in the recording, and
    `position` is where that run begins.

    The previous version scored a bag overlap per zone against a loose
    threshold, which admitted up to 49 zones from a single product and
    assembled ~6x too much text. Order is exactly the constraint that stops
    that: a zone the transmitter never read has words scattered through the
    transcript, not a contiguous run.
    """
    import difflib
    if not sec_toks or not heard:
        return 0.0, 0, 0
    sm = difflib.SequenceMatcher(None, heard, sec_toks, autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size]
    if not blocks:
        return 0.0, 0, 0
    covered = sum(b.size for b in blocks)
    return (covered / len(sec_toks), blocks[0].a,
            blocks[-1].a + blocks[-1].size)


def spoken_extent(secs, heard, min_cov=0.55):
    """Which zones this recording reads, IN ORDER. -> (text, n_zones, cov).

    Sections are aligned independently, then the best ORDERED subset is chosen
    with a max-weight increasing-subsequence DP over transcript position. A
    broadcast reads its zones in sequence, so a set of matches that cannot be
    put in order is not a reading -- it is coincidence, and the DP refuses it
    where a per-zone threshold could not.
    """
    cands = []
    for names, per in secs:
        st = section_text(names, per)
        cov, lo, hi = align_section(heard, toks(st))
        if cov >= min_cov and hi > lo:
            cands.append((lo, hi, cov, st))
    if not cands:
        return "", 0, 0.0
    cands.sort()
    n = len(cands)

    # ⚠ THE NON-OVERLAP CONSTRAINT IS THE WHOLE FIX. A max-weight increasing
    # subsequence keyed only on start position still rewards adding sections,
    # because every extra one raises the total -- which is how a 4x
    # over-assembly survived the first ordered version. But the transcript is
    # consumed ONCE: two zones cannot occupy the same seconds of audio. So a
    # candidate may follow another only if it starts at or after the previous
    # one ENDS. Sections landing on the same span are alternatives, not a
    # sequence, and the DP now has to choose between them.
    #
    # Weight is coverage x matched span, so a long genuine reading beats a
    # short coincidental one instead of counting the same.
    def w(c):
        return c[2] * (c[1] - c[0])

    best = [w(c) for c in cands]
    prev = [-1] * n
    for i in range(n):
        for j in range(i):
            if cands[j][1] <= cands[i][0] and best[j] + w(cands[i]) > best[i]:
                best[i] = best[j] + w(cands[i])
                prev[i] = j
    k = max(range(n), key=lambda i: best[i])
    chain = []
    while k != -1:
        chain.append(cands[k])
        k = prev[k]
    chain.reverse()
    text = " ".join(c[3] for c in chain)
    return text, len(chain), sum(c[2] for c in chain) / len(chain)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default=None)
    ap.add_argument("--max-dur-err", type=float, default=0.22,
                    help="|log(predicted/actual duration)|; 0.22 is ~25%")
    ap.add_argument("--wps", type=float, default=2.4,
                    help="speaking rate; calibrated from the data, see output")
    a = ap.parse_args()

    from wb_resolve import load_cache
    from wb_match import sidecar_for
    from wb_zone_cards import sections
    from vip_format import strip_envelope

    dec = json.loads(DECISIONS.read_text(encoding="utf-8"))
    # ⚠ Prefer the FULL deck. cards.json is trimmed by wb_deck.py to focus a
    # review session, and reading it here silently dropped 114 Tom pairs the
    # moment the deck was narrowed to Donna -- verification must not depend on
    # which subset someone is currently listening to.
    src = REVIEW / "cards.full.json"
    if not src.is_file():
        src = REVIEW / "cards.json"
    cards = {c["id"]: c for c in json.loads(src.read_text(encoding="utf-8"))}
    _listings, texts = load_cache()
    valset = json.loads((REVIEW.parent / "wb_valset.json").read_text(
        encoding="utf-8"))
    audio = {r["digest"]: r["audio"] for r in valset["all"]}
    by_office = {}
    for r in valset["all"]:
        by_office.setdefault(r["office"], []).append(r.get("product_id"))

    rows = [(k, d) for k, d in dec.items()
            if not d.get("skipped") and d.get("resolved")
            and (not a.voice or d.get("speaker") == a.voice)]
    print(f"{len(rows)} hand-resolved pairs"
          + (f" for voice={a.voice}" if a.voice else ""))

    sec_cache = {}

    def secs_of(pid):
        if pid not in sec_cache:
            raw = texts.get(pid)
            sec_cache[pid] = (sections(strip_envelope(
                raw, drop_namelists=False)[0]) if raw else [])
        return sec_cache[pid]

    good, scores, ctrl_scores, stat = [], [], [], Counter()
    for digest, d in rows:
        pid = d["pids"][0]
        card = cards.get(digest)
        sc = sidecar_for(audio.get(digest, ""))
        if not card or not sc or not Path(sc).is_file():
            stat["missing_inputs"] += 1
            continue
        tr = json.loads(Path(sc).read_text(encoding="utf-8"))
        heard = toks(tr["text"])
        secs = secs_of(pid)
        if not secs:
            stat["no_sections"] += 1
            continue
        vip, n_zones, cov = spoken_extent(secs, heard)
        if not vip:
            stat["no_zone_matched"] += 1
            continue
        dur = tr.get("duration") or 0.0
        nw = len(vip.split())
        err = duration_fit(nw, dur, a.wps)
        s = agreement(toks(vip), heard)
        scores.append((err, s))

        # CONTROL: the same audio against a different product, same office
        # ⚠ A control that silently produces nothing is not a passing control.
        # With the non-overlap constraint in place a wrong product often fails
        # to reconstruct AT ALL, which is the strongest possible result -- but
        # only if it is counted. Empty reconstructions are tallied, not
        # dropped, so "the control never ran" can never be mistaken for "the
        # control passed".
        others = [p for p in by_office.get(d.get("office"), []) if p and p != pid]
        if others:
            wsecs = secs_of(others[0])
            if not wsecs:
                stat["control_no_sections"] += 1
            else:
                wvip, _wz, _wc = spoken_extent(wsecs, heard)
                if not wvip:
                    stat["control_REFUSED_to_reconstruct"] += 1
                else:
                    stat["control_reconstructed"] += 1
                    ctrl_scores.append(
                        (duration_fit(len(wvip.split()), dur, a.wps),
                         agreement(toks(wvip), heard)))

        if err <= a.max_dur_err:
            good.append({"digest": digest, "product_id": pid,
                         "office": d.get("office"), "stem": d.get("stem"),
                         "speaker": d.get("speaker"),
                         "audio": audio.get(digest), "text": vip,
                         "words": nw, "duration": dur,
                         "dur_err": round(err, 3),
                         "agreement": round(s, 3), "n_zones": n_zones})
            stat["VERIFIED"] += 1
        else:
            stat["rejected_duration_mismatch"] += 1

    print("\noutcome")
    for k, v in stat.most_common():
        print(f"  {k:26s} {v}")

    def med(v, i=0):
        s = sorted(x[i] for x in v if x[i] != float("inf"))
        return s[len(s) // 2] if s else float("nan")

    if scores:
        print(f"\nDURATION FIT |log(pred/actual)|, lower is better")
        print(f"  correct pairs (n={len(scores):3d})  median {med(scores):.3f}")
        if ctrl_scores:
            print(f"  WRONG product (n={len(ctrl_scores):3d})  "
                  f"median {med(ctrl_scores):.3f}")
            sep = med(ctrl_scores) - med(scores)
            print(f"  separation {sep:+.3f}  (positive = correct fits better)")
            if sep < 0.05:
                print("  ⚠ GATE DOES NOT DISCRIMINATE. Do not measure on it.")
            else:
                print("  gate discriminates.")
        print(f"\nWORD AGREEMENT (diagnostic only -- circular, see docstring)")
        print(f"  correct median {med(scores, 1):.3f}"
              + (f"   wrong median {med(ctrl_scores, 1):.3f}"
                 if ctrl_scores else ""))

    OUT.write_text(json.dumps(good, indent=1), encoding="utf-8")
    print(f"\n{len(good)} pairs written to {OUT}")
    if good:
        tot = sum(1 for g in good if g["n_zones"] > 1)
        print(f"  {tot} of them are multi-zone reconstructions")
        print(f"\n  sample: {good[0]['stem']} agreement {good[0]['agreement']}")
        print(f"    VIP    : {good[0]['text'][:180]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
