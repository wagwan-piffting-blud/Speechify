"""Find transcript errors from TIMING alone, without knowing the format rules.

The CRS rule table is ~90% complete and each new rule has moved the metrics
enough to flip conclusions. This is the complementary instrument: it does not
care what the rules are. It asks a single question per sentence --

    after removing a global speaking rate, and excluding pauses, does this
    sentence take the time S4 took?

If it does not, we are almost certainly SAYING SOMETHING DIFFERENT there:
extra syllables from a mis-transcription, a missing word, or a number that
expands wrongly. That is a transcript bug the format rules did not catch.

METHOD
  * Sentences are the alignment anchor. Word-level 1:1 is not available --
    the FE expands numbers ("3:04" -> three spoken words), so our word-event
    count exceeds the transcript token count and any naive per-word pairing
    desynchronises precisely at the numbers.
  * Each sentence is rendered IN ISOLATION. That removes inter-sentence
    pauses from the measurement by construction, so what is left is speech
    duration -- the thing a word error changes.
  * A single global rate k is fitted robustly (median ratio) across all
    sentences, so an overall speed difference cannot masquerade as a local
    error.
  * residual = k * ours - S4, in seconds and as a percentage. Large POSITIVE
    means we take longer than S4: extra syllables, the signature of a
    mis-transcription. Large NEGATIVE means S4 said more than we do.
  * Pauses are reported SEPARATELY from the full-context render, so a pause
    difference is never mistaken for a word error.

    python crs_timing_align.py [stem ...]
"""
import json
import os
import re
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from tobi_map import TOM, EXE, SR

REF_DIRS = [Path(r"/home/wags/ctmp/extra_refs"), Path(r"/home/wags/ctmp/nws_direct")]
# Flag anything beyond this after the global rate is removed.
ABS_S = 0.25          # seconds
REL_PCT = 18.0        # percent of the sentence's own S4 duration


def find_ref(stem):
    for d in REF_DIRS:
        p = d / f"{stem}.crs.words.json"
        if p.exists():
            return p, d / f"{stem}.crs.txt"
    return None, None


def sentences(words):
    """Group aligned words into sentences on terminal punctuation."""
    out, cur = [], []
    for w in words:
        cur.append(w)
        if re.search(r"[.!?]$", w["word"]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def render(text, rate=None):
    out = Path(r"/home/wags/ctmp/_ta.wav")
    wev = Path(r"/home/wags/ctmp/_ta.wev")
    env = os.environ.copy()
    for e in [e for e in env if e.startswith("SPFY_")]:
        env.pop(e, None)
    env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    if rate:
        env["SPFY_RATE"] = rate
    subprocess.run([EXE, str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                    str(TOM / "tom.vcf"), text, str(out)],
                   capture_output=True, env=env, check=False)
    with wave.open(str(out)) as w:
        dur = w.getnframes() / w.getframerate()
    ons = [int(l.split()[0]) / SR for l in wev.read_text().splitlines()
           if l.split()]
    return dur, ons


def analyse(stem):
    wp, tp = find_ref(stem)
    if not wp:
        print(f"{stem}: no .crs.words.json -- run crs_realign.py first")
        return
    words = json.loads(wp.read_text())
    sents = sentences(words)

    # Isolated renders are used ONLY to learn how many spoken words each
    # sentence produces (the FE expands numbers, so token count will not do).
    # Their DURATIONS are deliberately not used: every isolated render adds
    # its own FE lead-in/lead-out padding, and summing 23 of those inflates
    # "ours" by seconds, which would bias the fitted rate all by itself.
    counts = []
    for s in sents:
        _d, ons = render(" ".join(w["word"] for w in s))
        counts.append(len(ons))

    # Everything measured is a FIRST-ONSET to LAST-ONSET span, on both sides,
    # taken from ONE full-context render. That excludes per-render padding,
    # the final word's own duration and any trailing pause -- so what remains
    # is comparable articulation time.
    _full_d, full_ons = render(Path(tp).read_text(encoding="utf-8"))
    rows, cur = [], 0
    for s, n in zip(sents, counts):
        i0, i1 = cur, cur + n - 1
        cur += n
        if i1 >= len(full_ons) or n < 2 or len(s) < 2:
            continue                     # need >=2 onsets to have a span
        rows.append({
            "text": " ".join(w["word"] for w in s),
            "s4": s[-1]["start"] - s[0]["start"],
            "ours": full_ons[i1] - full_ons[i0],
            "ntok": len(s), "nspoken": n,
            "i0": i0, "i1": i1, "s": s,
        })

    # Robust global rate: median of per-sentence ratios, ignoring very short
    # sentences where onset/offset noise dominates.
    usable = [r for r in rows if r["s4"] > 1.0 and r["ours"] > 0.2]
    if not usable:
        print(f"{stem}: nothing measurable")
        return
    k = float(np.median([r["s4"] / r["ours"] for r in usable]))

    for r in rows:
        r["pred"] = k * r["ours"]
        r["res"] = r["pred"] - r["s4"]
        r["pct"] = 100.0 * r["res"] / r["s4"] if r["s4"] > 0 else 0.0
        r["flag"] = (abs(r["res"]) > ABS_S and abs(r["pct"]) > REL_PCT
                     and r["s4"] > 1.0)

    tot_s4 = sum(r["s4"] for r in rows)
    tot_ours = sum(r["ours"] for r in rows)
    resid = sum(abs(r["res"]) for r in rows)
    print(f"\n===== {stem} =====")
    print(f"  {len(sents)} sentences | global rate k = {k:.4f} "
          f"(S4 speaks {100*(k-1):+.1f}% vs us) | speech {tot_ours:.1f}s "
          f"-> {tot_s4:.1f}s")
    print(f"  unexplained |residual| after rate = {resid:.2f}s "
          f"({100*resid/tot_s4:.1f}% of S4 speech time)")

    flagged = [r for r in rows if r["flag"]]
    print(f"\n  {'#':>3s} {'S4':>6s} {'ours':>6s} {'pred':>6s} {'resid':>7s} "
          f"{'%':>7s} {'tok':>4s} {'spk':>4s}  sentence")
    print("  " + "-" * 104)
    for i, r in enumerate(rows):
        mark = " <<<" if r["flag"] else ""
        txt = r["text"] if len(r["text"]) <= 46 else r["text"][:43] + "..."
        print(f"  {i:3d} {r['s4']:6.2f} {r['ours']:6.2f} {r['pred']:6.2f} "
              f"{r['res']:+7.2f} {r['pct']:+6.1f}% {r['ntok']:4d} "
              f"{r['nspoken']:4d}  {txt}{mark}")

    if flagged:
        print(f"\n  ⚠ {len(flagged)} sentence(s) whose duration is NOT "
              f"explained by rate or pauses.")
        print("    Positive residual = we take longer than S4 => likely "
              "EXTRA/mis-expanded words.")
        print("    Negative residual = S4 takes longer => likely a MISSING "
              "or under-expanded word.")
        for r in flagged:
            print(f"      [{r['res']:+.2f}s, {r['pct']:+.0f}%] "
                  f"{r['ntok']} tokens -> {r['nspoken']} spoken: {r['text']}")
    else:
        print("\n  ✓ no sentence-level timing anomalies; every duration is "
              "explained by the global rate.")

    # Pauses, measured separately and with the SAME construction on both
    # sides (last-word onset of sentence i -> first-word onset of sentence
    # i+1), so a pause difference can never be read as a word error.
    gaps_ours, gaps_s4 = [], []
    for a, b in zip(rows, rows[1:]):
        gaps_ours.append(full_ons[b["i0"]] - full_ons[a["i1"]])
        gaps_s4.append(b["s"][0]["start"] - a["s"][-1]["start"])
    if gaps_ours:
        go, gs = float(np.sum(gaps_ours)), float(np.sum(gaps_s4))
        print(f"\n  BOUNDARY TIME (last-word onset -> next sentence onset), "
              f"{len(gaps_ours)} boundaries:")
        print(f"    ours {go:6.2f}s   S4 {gs:6.2f}s   S4 has "
              f"{gs-go:+.2f}s more")
        print(f"    articulation (sum of spans): ours {tot_ours:6.2f}s   "
              f"S4 {tot_s4:6.2f}s   S4 has {tot_s4-tot_ours:+.2f}s more")
        share = (gs - go) / ((gs - go) + (tot_s4 - tot_ours)) \
            if abs((gs - go) + (tot_s4 - tot_ours)) > 1e-6 else float("nan")
        print(f"    => of S4's total extra time, "
              f"{100*share:.0f}% is boundary/pause, "
              f"{100*(1-share):.0f}% is articulation")
    print(f"\n  full render emits {len(full_ons)} word events against "
          f"{len(words)} transcript tokens "
          f"({len(full_ons)-len(words):+d}; numbers legitimately expand)")


def main():
    stems = sys.argv[1:]
    if not stems:
        stems = sorted({p.name.replace(".crs.words.json", "")
                        for d in REF_DIRS for p in d.glob("*.crs.words.json")})
    for s in stems:
        analyse(s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
