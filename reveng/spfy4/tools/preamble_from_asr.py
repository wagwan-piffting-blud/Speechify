"""Derive the PER-OFFICE carrier phrase from ASR instead of guessing it.

`wb_format.PREAMBLE` was built by ear from a handful of LOX recordings, and two
entries are still open: HWO is known to be per-office ("Now here is the
hazardous weather outlook for..." vs "This hazardous weather outlook is
for...") and CWF was never established at all
([[reference_crs_speaks_zone_name_only]]).

The harvest's cached transcripts already contain the answer. The carrier is
everything the recording says BEFORE the first forecast-period label, and those
labels are a small closed set (TONIGHT, TODAY, THIS AFTERNOON, ...). So:

    carrier = transcript[: first period label]

⚠ This reads ASR text, which is exactly what the project refuses to synthesise.
That is fine here and only here: the output is a TEMPLATE that a human reads and
approves, not text handed to the engine. ASR gets function words right; it is
place names it mangles, and the carrier's variable part is a zone name we
already hold verbatim.

Evidence that this was needed: akq recordings open "The area forecast." with NO
zone name, which is why 21 harvest failures scored zone 0.00 -- not a bad pick,
a different carrier.
"""
import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import asr_segment_pick as asp                               # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"

# The first forecast period label ends the carrier. Closed set, deliberately.
PERIOD = re.compile(
    r"\b(REST OF TONIGHT|TONIGHT|TODAY|THIS AFTERNOON|THIS EVENING|"
    r"THIS MORNING|OVERNIGHT|"
    r"MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)\b")


def carrier_of(text):
    """The spoken preamble: everything before the first period label.

    ⚠ Returns None when no period label is found. Without the boundary we do
    not know where the carrier ends, and the earlier version's fallback of
    "first 200 chars" simply returned body text.
    """
    t = re.sub(r"\s+", " ", (text or "")).strip()
    m = PERIOD.search(t.upper())
    if not m:
        return None
    return t[:m.start()].strip(" .,") or None


"""✝ REMOVED: an automatic "is this body text?" guard.

The idea was sound -- a carrier appears in NO product
([[reference_crs_speaks_zone_name_only]]) -- but every implementation of it
flip-flopped, because carrier phrases are built from the SAME VOCABULARY as
product headers: "NATIONAL WEATHER SERVICE", "FORECAST", "HAZARDOUS WEATHER
OUTLOOK" all occur in the MND header of the very product they announce. Tuned
one way it rejected rah/riw/lwx/ind (all genuine); tuned the other it kept
pbz's synopsis. A threshold that has to be trimmed until it agrees with the
answer is not evidence.

Decided empirically instead: `pil_refix_harvest.py` renders every candidate
BOTH ways -- global PREAMBLE vs the ASR-derived carrier -- and keeps whichever
fits the recording's DURATION better, per office. That is falsifiable, it
optimises the quantity actually being gated, and a carrier that is really body
text makes the ratio worse and loses on its own.
"""


def common_prefix(carriers):
    """The invariant head shared by every carrier in the group, word-wise.

    ⚠ An earlier version tried to substitute the zone name out of each carrier
    to make a template. It needed the zone names to do that and did not have
    them, so it collapsed almost nothing (rah: 21 distinct forms from 26 files)
    and mangled akq's "The area forecast" into "The {area}".

    The common prefix needs no zone names at all: the office's fixed wording is
    exactly the part every recording shares, and the zone name is exactly the
    part where they diverge. What follows the prefix IS the variable slot.
    """
    if not carriers:
        return "", 0
    split = [c.split() for c in carriers]
    n = 0
    while n < min(len(s) for s in split):
        w = split[0][n].lower().strip(",.")
        if any(s[n].lower().strip(",.") != w for s in split):
            break
        n += 1
    return " ".join(split[0][:n]), n


def common_suffix(carriers, skip):
    """Same idea from the right, on what is left after the shared prefix.

    LOX says "The forecast for {area} FOLLOWS." -- the tail is part of the
    template too, and dropping it would shorten every render.
    """
    tails = [c.split()[skip:] for c in carriers]
    if not tails or min(len(t) for t in tails) == 0:
        return "", 0
    n = 0
    while n < min(len(t) for t in tails):
        w = tails[0][-1 - n].lower().strip(",.")
        if any(t[-1 - n].lower().strip(",.") != w for t in tails):
            break
        n += 1
    return (" ".join(tails[0][len(tails[0]) - n:]) if n else ""), n


def derive_template(carriers):
    """-> dict(template, names_zone, confident, n, prefix_words)

    `names_zone` is False when every recording says the SAME thing -- akq's
    "The area forecast" has no variable part, so there is no zone name in it
    and the carrier signal in the segment picker has nothing to match.
    """
    pre, npre = common_prefix(carriers)
    identical = len(set(carriers)) == 1
    if identical:
        return {"template": carriers[0].rstrip(" .") + ".", "names_zone": False,
                "confident": len(carriers) >= 3, "n": len(carriers),
                "prefix_words": npre}
    suf, _nsuf = common_suffix(carriers, npre)
    tpl = " ".join(x for x in (pre, "{area}", suf) if x).strip()
    return {"template": tpl.rstrip(" .") + ".", "names_zone": True,
            "confident": len(carriers) >= 3 and npre >= 3,
            "n": len(carriers), "prefix_words": npre}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-n", type=int, default=2)
    a = ap.parse_args()

    man = json.loads((DATA / "pil_refix_manifest.json").read_text("utf-8"))
    fails = json.loads((DATA / "pil_refix_failures.json").read_text("utf-8"))
    print(f"{len(man)} accepted + {len(fails)} rejected captures\n")

    # Accepted rows carry no transcript (kept out of the manifest), so pull it
    # back from the content-addressed ASR cache.
    # ⚠ The body test must compare against the WHOLE PRODUCT, not the segment
    # we selected. pbz's "carrier" is the product's opening SYNOPSIS, which
    # lives outside the zone segment -- so checking the segment alone let it
    # through. Bodies come from the IEM cache, no network.
    import sqlite3
    cc = sqlite3.connect(DATA / "iem_cache.sqlite")
    bodies = {u.rsplit("/", 1)[-1]: b for u, b, s
              in cc.execute("select url,body,status from cache")
              if s == 200 and b and "/nwstext/" in u}

    rows = []
    for g in man:
        p = Path(g["audio"])
        if not p.exists():
            continue
        h = hashlib.sha1(p.read_bytes()).hexdigest()
        cp = asp.CACHE_DIR / f"{h}.json"
        if cp.exists():
            rows.append((g["office"], g["pil"][:3],
                         json.loads(cp.read_text(encoding="utf-8"))["text"],
                         bodies.get(g.get("pid", ""), "")))
    for r in fails:
        rows.append((r["office"], r["pil"][:3], r["asr_head"],
                     bodies.get(r.get("pid", ""), "")))
    print(f"{len(rows)} transcripts available\n")

    groups = collections.defaultdict(list)
    rends = collections.defaultdict(list)
    for off, prod, text, rend in rows:
        c = carrier_of(text)
        if c and 4 <= len(c) <= 160:
            groups[(off, prod)].append(c)
            rends[(off, prod)].append(rend)

    print("PER-OFFICE CARRIER PHRASES  (n >= "
          f"{a.min_n}, most common form shown)")
    print("-" * 74)
    out = {}
    for (off, prod), cs in sorted(groups.items()):
        if len(cs) < a.min_n:
            continue
        t = derive_template(cs)
        t["example"] = cs[0]
        out[f"{off}:{prod}"] = t
        mark = "OK " if t["confident"] else "low"
        zn = "" if t["names_zone"] else "  [NO ZONE NAME]"
        print(f"  {off:<5s} {prod:<4s} n={t['n']:>3d} {mark} "
              f"{t['template'][:52]}{zn}")

    p = DATA / "carrier_phrases_asr.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")

    conf = [k for k, v in out.items() if v["confident"]]
    print(f"\n{len(conf)}/{len(out)} groups CONFIDENT enough to apply "
          f"(n>=3 and >=3 shared words, or all identical)")
    print("⭐ OPEN ITEMS this closes -- HWO (known per-office) and CWF:")
    for k, v in sorted(out.items()):
        if k.split(":")[1] in ("HWO", "CWF"):
            print(f"   {k:<10s} n={v['n']:<3d} "
                  f"{'OK ' if v['confident'] else 'low'} {v['template'][:48]}")
    print("\n⚠ These are ASR text: wording is reliable, place names are not."
          "\n  Confirm by ear before writing any of them into wb_format.PREAMBLE.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
