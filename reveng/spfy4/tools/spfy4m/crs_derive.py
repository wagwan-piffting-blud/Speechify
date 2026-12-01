"""Derive the CRS text transformation EMPIRICALLY from 220 verified pairs.

We now hold both ends of the pipeline:

    NWS product text  ->  [CRS transform]  ->  Speechify  ->  audio  ->  SRT
    ^^^^ verified/                                                       ^^^^

The middle stage is what every hand-written rule in `crs_format.py` was
guessing at. With 220 aligned pairs it can be MEASURED instead: align the
product against the transcript and every systematic replacement that survives
across many products is a CRS rule.

⚠ The SRT side is Whisper, so it carries its own errors. That is exactly why
SUPPORT matters: a substitution seen once is probably an ASR mistake, one
seen 40 times across different offices and years is the transform. Rules are
reported with their support count and the number of distinct WFOs, and
anything below `--min-support` is withheld.

⚠ Pause/comma VALUES are per-office and NOT portable (user, 2026-08-05).
This derives the ORTHOGRAPHIC transform only; timing must still be measured
per office from audio.

    python crs_derive.py [--min-support 3] [--wfo-min 2]
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spfy4m.parallel import pmap, default_workers

DATA = Path(__file__).resolve().parents[2] / "data"
MANIFEST = DATA / "verified_manifest.json"
VERIFIED = DATA / "verified"
SRT_ROOT = Path(r"/mnt/d/__crs/srt")

# Everything above the broadcast body, plus the trailers CRS never speaks.
HEADER_END = re.compile(r"^(?:BULLETIN|\.\.\.|THE NATIONAL WEATHER SERVICE)",
                        re.M)
DROP = re.compile(
    r"^(?:LAT\.\.\.LON|TIME\.\.\.MOT\.\.\.LOC|\$\$|&&|[A-Z]{2,3}/[A-Z]{2,3}$"
    r"|\d{3,4}\s*$|[A-Z]{4}\d{2} K[A-Z]{3}|/O\.|[A-Z]{3}C\d{3})", re.M)


def product_body(text):
    """The part CRS would actually broadcast."""
    m = HEADER_END.search(text)
    body = text[m.start():] if m else text
    keep = [l for l in body.splitlines()
            if l.strip() and not DROP.match(l.strip())]
    body = " ".join(keep)
    body = re.split(r"LAT\.\.\.LON|\$\$", body)[0]
    return body


def toks(text):
    """Lowercase word/number tokens; ellipses become a break marker."""
    text = re.sub(r"\.{2,}", " <brk> ", text.lower())
    return re.findall(r"<brk>|[a-z]+|\d+", text)


def srt_body(name):
    p = next(SRT_ROOT.rglob(name), None)
    if not p:
        return ""
    raw = p.read_text(encoding="utf-8", errors="replace")
    body = " ".join(l for l in raw.splitlines()
                    if l.strip() and "-->" not in l and not l.strip().isdigit())
    return re.sub(r"\[[^\]]{0,20}\]", " ", body)


def pair_rules(entry):
    """[(src, dst)] replacements for one product/transcript pair."""
    ptxt = (VERIFIED / entry["product"]).read_text(encoding="utf-8",
                                                   errors="replace")
    stxt = srt_body(entry["srt"])
    if not stxt:
        return []
    a, b = toks(product_body(ptxt)), toks(stxt)
    out = []
    sm = SequenceMatcher(a=a, b=b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        src, dst = a[i1:i2], b[j1:j2]
        # Long blocks are alignment drift, not a lexical rule.
        if len(src) > 4 or len(dst) > 5 or (not src and not dst):
            continue
        out.append((" ".join(src), " ".join(dst), entry["wfo"]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-support", type=int, default=3)
    ap.add_argument("--wfo-min", type=int, default=2)
    ap.add_argument("--top", type=int, default=45)
    a = ap.parse_args()

    entries = json.loads(MANIFEST.read_text())
    print(f"deriving from {len(entries)} verified product/transcript pairs")
    res = pmap(pair_rules, entries, workers=default_workers(),
               desc="aligning pairs", unit="pair")

    counts = Counter()
    wfos = defaultdict(set)
    for r in res:
        if not isinstance(r, list):
            continue
        for src, dst, wfo in r:
            counts[(src, dst)] += 1
            wfos[(src, dst)].add(wfo)

    rules = [(n, len(wfos[k]), k[0], k[1]) for k, n in counts.items()
             if n >= a.min_support and len(wfos[k]) >= a.wfo_min]
    rules.sort(reverse=True)

    print(f"\n{len(counts)} raw replacements -> {len(rules)} with support "
          f">={a.min_support} across >={a.wfo_min} offices\n")
    print(f"{'n':>4s} {'WFOs':>5s}  {'PRODUCT SAYS':38s} -> SPOKEN AS")
    print("-" * 92)
    for n, nw, src, dst in rules[:a.top]:
        print(f"{n:4d} {nw:5d}  {src[:38]:38s} -> {dst[:34]}")

    out = [{"support": n, "wfos": nw, "src": src, "dst": dst}
           for n, nw, src, dst in rules]
    (DATA / "crs_derived_rules.json").write_text(json.dumps(out, indent=1))
    print(f"\nwrote {DATA / 'crs_derived_rules.json'}")

    # Cross-check the hand-written rules against what the data actually shows.
    print("\nHAND-WRITTEN RULES vs DERIVED EVIDENCE:")
    for label, probe in (("mph -> miles an hour", ("mph", "miles an hour")),
                         ("EST -> eastern standard time",
                          ("est", "eastern standard time")),
                         ("ellipsis is a break", ("<brk>", ""))):
        hits = [(n, nw, s, d) for n, nw, s, d in rules
                if probe[0] in s and (not probe[1] or probe[1] in d)]
        best = max(hits, default=None)
        print(f"   {label:34s} "
              + (f"CONFIRMED n={best[0]} across {best[1]} WFOs"
                 if best else "no direct evidence at this support level"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
