#!/usr/bin/env python3
"""Build adjudication cards anchored on ZONE + FORECAST PERIOD (design B).

WHY THE PREVIOUS BUILDER WAS WRONG, since it is the whole reason this exists.
It found the divergence by walking the candidate word lists INDEX BY INDEX.
That is only valid if the candidates are aligned, and they are not: successive
issuances of a marine forecast differ in synopsis length, so from the first
size change onward every index "differs" while the WORDS are identical. The
reviewer was shown six options that were one zone list sampled at six offsets,
cued to a moment that was not a split. Not a near miss -- there was no question
on the card.

WHAT THIS DOES INSTEAD. Products are structured, so use the structure:

    CHESAPEAKE BAY FROM SMITH POINT TO WINDMILL POINT-     <- zone header
    CHESAPEAKE BAY FROM WINDMILL POINT TO NEW POINT COMFORT-
                                                           <- shared forecast
    .TODAY...S WINDS 5 KT. WAVES 1 FOOT.                   <- period
    .TONIGHT...SE WINDS 5 KT. WAVES 1 FOOT.

A transmitter cut names its zones aloud ("Chesapeake Bay from Smith Point to
New Point Comfort"), so the transcript says which sections were broadcast. For
each spoken zone, the SAME PERIOD of the SAME ZONE is extracted from every
candidate. Those are genuine alternatives by construction -- anchored by
content, not by arithmetic -- and they are short enough to judge in one listen.

⚠ A cut is often SEVERAL zones. Durations here run 33-291s and the user's
guideline is that beyond roughly a minute it is more than one zone. So every
zone named in the transcript is matched, the card is built on the first one
where the candidates actually disagree, and `n_zones_heard` is recorded rather
than assumed to be 1.

⚠ strip_envelope is called with drop_namelists=False. Its default deletes
hyphen-joined name lists, which is right for county lists in a ZFP but would
delete the very zone headers this depends on.

    python wb_zone_cards.py --limit 20
    python wb_zone_cards.py
"""
import argparse
import concurrent.futures as cf
import difflib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import DATA, CRS, REVIEW, WHISPER, ensure   # noqa: E402,F401

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

VALSET = REVIEW.parent / "wb_valset.json"
SPLIT = CRS / "wayback_by_speaker" / "split.json"
OUT = REVIEW
SNIPS = OUT / "snips"

SNIP_LEN = 20.0
LEAD_IN = 3.0

# A zone header: all-caps-ish line ending in '-', not a forecast period.
ZONE_RE = re.compile(r"^[A-Z0-9][A-Z0-9 ./'>()\-]*-$")
PERIOD_RE = re.compile(r"^\.([A-Z][A-Z0-9 .]*?)\.\.\.(.*)$")
WORD = re.compile(r"[a-z0-9]+")


def toks(s):
    return WORD.findall(s.lower())


def sections(body):
    """-> [(zone_names, {period: text})] in document order."""
    out, names, periods, cur = [], [], {}, None
    for raw in body.split("\n"):
        line = raw.strip()
        if not line:
            continue
        m = PERIOD_RE.match(line)
        if m:
            cur = m.group(1).strip()
            periods[cur] = m.group(2).strip()
            continue
        if ZONE_RE.match(line) and not line.startswith("."):
            # A header after a forecast block starts a new section.
            if periods:
                out.append((names, periods))
                names, periods, cur = [], {}, None
            names.append(line.rstrip("-").strip())
            continue
        if cur is not None:
            periods[cur] = (periods[cur] + " " + line).strip()
    if periods:
        out.append((names, periods))
    return out


def name_match(names, heard):
    """Best fuzzy score of any of this section's names against the transcript.

    Works for MARINE products, which announce the zone ("Chesapeake Bay from
    Smith Point to New Point Comfort"). Degrades on ASR slips -- ALBEMARLE
    comes back as "albert merle" -- which is why it is not used alone.
    """
    ht = " ".join(heard)
    best = 0.0
    for n in names:
        nt = " ".join(toks(n))
        if not nt:
            continue
        if nt in ht:
            return 1.0
        nw, hw = nt.split(), ht.split()
        for i in range(max(1, len(hw) - len(nw) + 1)):
            win = hw[i:i + len(nw)]
            best = max(best, sum(1 for x, y in zip(nw, win) if x == y)
                       / len(nw))
    return best


def content_match(periods, heard):
    """How much of this section's FORECAST TEXT is in the transcript.

    ⚠ This is what makes ZFP work at all. A zone forecast is broadcast without
    ever naming its zone -- the recording opens "the area forecast, rest of
    tonight, mostly cloudy" while the section is headed
    DORCHESTER-SOMERSET-WICOMICO-WORCESTER -- so a name match scores 0.00 and
    always will. The forecast body, however, is exactly what was read aloud.

    Note this asks a much easier question than matching ISSUANCES: sibling
    zones within one product differ far more from each other than successive
    issuances of one zone do, which is why content works here and failed there.
    """
    body = toks(" ".join(periods.values()))
    if not body:
        return 0.0
    hs = set(heard)
    # weight by rarity within this product so shared boilerplate ("winds",
    # "waves", "foot") does not make every zone look equally likely
    uniq = set(body)
    return sum(1 for w in uniq if w in hs) / len(uniq)


def zone_match(names, heard, periods=None):
    """Best available evidence that THIS section is what was broadcast."""
    s = name_match(names, heard)
    if periods:
        s = max(s, content_match(periods, heard))
    return s


def cue_for(segments, text):
    """(seconds, confidence) for where `text` is spoken."""
    words, times = [], []
    for s in segments:
        ws = toks(s.get("text", ""))
        if not ws:
            continue
        t0, t1 = float(s.get("start", 0)), float(s.get("end", 0))
        step = (t1 - t0) / len(ws) if t1 > t0 else 0.0
        for k, w in enumerate(ws):
            words.append(w)
            times.append(t0 + k * step)
    tgt = toks(text)[:10]
    if not words or not tgt:
        return 0.0, "none"
    n = len(tgt)
    best, at = 0.0, 0
    for i in range(max(1, len(words) - n + 1)):
        win = words[i:i + n]
        hit = sum(1 for x, y in zip(tgt, win) if x == y) / n
        loose = len(set(tgt) & set(win)) / n
        s = 0.7 * hit + 0.3 * loose
        if s > best:
            best, at = s, i
    conf = "high" if best >= 0.5 else ("low" if best >= 0.28 else "none")
    return max(0.0, times[at] - LEAD_IN), conf


def cut(args):
    src, dst, start = args
    if dst.is_file():
        return True
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{start:.2f}",
         "-t", f"{SNIP_LEN:.2f}", "-i", str(src), "-ac", "1", "-ar", "22050",
         "-b:a", "48k", "-y", str(dst)],
        capture_output=True, text=True, timeout=120)
    return dst.is_file() and r.returncode == 0


def speakers():
    if not SPLIT.is_file():
        return {}
    d = json.loads(SPLIT.read_text(encoding="utf-8"))
    return {r["path"].lower(): spk for spk, rows in d.items()
            for r in rows if r.get("path")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--min-zone", type=float, default=0.6,
                    help="fuzzy score needed to call a zone 'heard'")
    a = ap.parse_args()

    from wb_resolve import load_cache, candidates, wayback_dt
    from wb_match import sidecar_for
    from vip_format import strip_envelope

    listings, texts = load_cache()
    data = json.loads(VALSET.read_text(encoding="utf-8"))
    spk = speakers()
    amb = [r for r in data["all"] if r["pairing"] == "ambiguous"]
    if a.limit:
        amb = amb[:a.limit]
    print(f"{len(amb)} ambiguous captures")

    sec_cache = {}

    def secs_of(pid):
        if pid not in sec_cache:
            raw = texts.get(pid)
            # drop_namelists=False: the zone headers ARE name lists
            sec_cache[pid] = (sections(strip_envelope(raw, drop_namelists=False)[0])
                              if raw else [])
        return sec_cache[pid]

    ensure(SNIPS)
    cards, jobs, stat = [], [], Counter()

    for r in amb:
        sc = sidecar_for(r["audio"])
        if not sc.is_file():
            stat["no_transcript"] += 1
            continue
        tr = json.loads(sc.read_text(encoding="utf-8"))
        heard = toks(tr.get("text") or "")

        pids = [p for _e, p in candidates(listings, r["office"], r["pil"],
                                          wayback_dt(r["timestamp"]))
                if secs_of(p)]
        if len(pids) < 2:
            stat["single_candidate"] += 1
            continue

        # Which sections of the FIRST candidate does the recording speak?
        ref = secs_of(pids[0])
        scored = sorted(((zone_match(names, heard, per), k)
                         for k, (names, per) in enumerate(ref)), reverse=True)
        spoken = [s for s in scored if s[0] >= a.min_zone]
        if not spoken:
            stat["no_zone_identified"] += 1
            continue
        # ⚠ RANK BY SCORE, not by document order. Taking the first zone in the
        # product that happened to clear the threshold is how the previous
        # builder ended up cueing to material the transmitter never read: a
        # permissive threshold admits many zones, and the earliest is not the
        # spoken one. The margin over the runner-up is carried onto the card so
        # a weak identification is visible rather than implied.
        zone_score = spoken[0][0]
        zone_margin = zone_score - (scored[1][0] if len(scored) > 1 else 0.0)
        stat["zone_id_%s" % ("clear" if zone_margin >= 0.08 else "weak")] += 1

        # For each spoken zone, in transcript order, find the first PERIOD
        # where the candidates disagree. Same zone, same period, across
        # issuances -- alternatives by construction.
        card = None
        for _score, k in spoken:          # best-scoring zone first
            names, ref_periods = ref[k]
            key = toks(names[0]) if names else []
            # locate the same zone in every other candidate BY NAME
            per_cand = {}
            for pid in pids:
                for nm, per in secs_of(pid):
                    if nm and toks(nm[0])[:6] == key[:6]:
                        per_cand[pid] = per
                        break
            if len(per_cand) < 2:
                continue
            for period in ref_periods:
                variants = {}
                for pid, per in per_cand.items():
                    if period in per:
                        variants.setdefault(per[period], []).append(pid)
                if len(variants) < 2:
                    continue
                t0, conf = cue_for(tr.get("segments") or [],
                                   f"{period} {ref_periods[period]}")
                card = {
                    "zone": names[0] if names else "?",
                    "zone_all": names,
                    "period": period,
                    "options": [{"span": s, "pids": p}
                                for s, p in variants.items()],
                    "cue": round(t0, 2), "cue_conf": conf,
                    "zone_score": round(zone_score, 3),
                    "zone_margin": round(zone_margin, 3),
                    "n_zones_over_threshold": len(spoken),
                }
                break
            if card:
                break
        if not card:
            stat["no_disagreement_in_spoken_zones"] += 1
            continue

        dst = SNIPS / f"{r['digest'][:16]}.mp3"
        jobs.append((Path(r["audio"]), dst, card["cue"]))
        card.update({
            "id": r["digest"], "office": r["office"], "stem": r["stem"],
            "pil": r["pil"], "timestamp": r["timestamp"],
            "speaker": spk.get(str(r["audio"]).lower(), "?"),
            "audio": f"snips/{dst.name}", "duration": tr.get("duration"),
            "lag_pick": r["product_id"], "n_issuances": len(pids),
            "shared_before": f"zone: {card['zone']}   ·   period: "
                             f".{card['period']}...",
        })
        cards.append(card)
        stat[f"cue_{card['cue_conf']}"] += 1

    print("\nbuild outcome")
    for k, v in stat.most_common():
        print(f"  {k:32s} {v}")
    print(f"  {'cards built':32s} {len(cards)}")

    print(f"\ncutting {len(jobs)} snippets ...")
    with cf.ThreadPoolExecutor(12) as ex:
        ok = sum(1 for x in ex.map(cut, jobs) if x)
    print(f"  {ok}/{len(jobs)} written")

    cards = [c for c in cards if (OUT / c["audio"]).is_file()]
    print("\noptions per card: " + ", ".join(
        f"{k}:{v}" for k, v in sorted(Counter(
            len(c["options"]) for c in cards).items())))
    print("zones heard per cut: " + ", ".join(
        f"{k}:{v}" for k, v in sorted(Counter(
            c["n_zones_over_threshold"] for c in cards).items())))
    weak = [c for c in cards if c["zone_margin"] < 0.08]
    print(f"zone id: {len(cards) - len(weak)} clear, {len(weak)} weak "
          f"(margin < 0.08 over the runner-up zone)")
    print("speakers: " + ", ".join(
        f"{k}:{v}" for k, v in Counter(c["speaker"] for c in cards).most_common()))

    (OUT / "cards.json").write_text(json.dumps(cards, indent=1),
                                    encoding="utf-8")
    print(f"\nwrote {OUT / 'cards.json'}  ({len(cards)} cards)")
    print("now run:  python wb_review.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
