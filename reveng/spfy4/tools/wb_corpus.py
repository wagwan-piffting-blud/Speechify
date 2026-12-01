"""(audio, VERBATIM spoken text) pairs from the Wayback haul -- the scale-up.

WHY
---
Every matched-text prosody measurement in this project has been stuck at n = 1
because only `NWS_Warning` had text that was not derived from the audio being
measured. `.crs.words.json` is a Whisper guess AT the target
([[feedback_crs_text_layers]]), so using it to align that same target is
circular, and it audited at 8.8% token error.

`wayback.sqlite` holds 122 captures whose product text came from IEM -- an
ARCHIVE, fetched independently of the audio. That text is not a transcript of
the recording; it is the document the recording was made FROM. Different thing,
and admissible.

TWO STRATA, AND ONLY ONE IS JUDGEMENT-FREE
------------------------------------------
    zone   96 captures, all LAX (lox/sgx). `texts.zone` names the UGC code, so
           the segment is resolved by CODE MATCH -- no picking, no ASR.
           ⚠ ONE OFFICE PAIR. Per-office prosody spans 2.41x on pause and
           1.79x on words/sec, so this stratum cannot speak to office spread.

    pil    38 captures over 13 offices. A multi-segment product here has no
           zone in its filename, so WHICH segment was broadcast is a judgement.
           Resolved by word-count plausibility against the recording's own
           duration, which is a weaker basis and is reported apart.

CLI IS EXCLUDED BY USER RULING, and it would fail anyway: a climate report is
RAW DATA and CRS composes the prose around it, so the product text is not what
was spoken. `wb_format.py` measured ~76 spoken chars/sec implied against a
~15 chars/sec ruler -- only about a fifth of a CLI is read aloud.

WHAT IS AND IS NOT DERIVED
--------------------------
    envelope strip, `...` -> phrase break, leading `.` dropped   wb_format
    HHMM -> H:MM, AM/PM, MPH, unit abbreviations                 vip_format
    carrier phrase ("The forecast for X follows.")               NOT ADDED

The carrier is per-office and its table (`carrier_phrases_asr.json`) is gone.
It is left out deliberately rather than guessed: CTC forced alignment absorbs
audio that has no words as blank frames, so unmodelled speech at the head or
tail costs alignment nothing. Words with no audio are what breaks it, and that
is the failure adding a wrong carrier would cause.

    python wb_corpus.py                 # audit the pairing, write the manifest
    python wb_corpus.py --dump LAXCAZ034
"""
import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wb_format                                              # noqa: E402
import vip_format                                             # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
DB = DATA / "wayback.sqlite"
MANIFEST = DATA / "wb_pairs.json"

# Raw-data products: CRS composes the prose, the text is not the speech.
EXCLUDE_CLASS = {"CLI", "HWR"}
# Plausible speaking rate. Measured across 31 offices the range is 2.13-2.83
# words/sec; this is deliberately wider than that so it rejects only the
# wrong-segment cases (a whole product lands 5-15x) and not a slow office.
WPS_LO, WPS_HI = 1.2, 4.5


def seg_text(raw_seg, zone, pil, office):
    """One `$$` segment -> the words CRS handed the engine, no carrier.

    ⚠ `office` is passed as None to `to_speechify` ON PURPOSE. Its lox-only
    `MPH -> "miles an hour"` branch and `vip_format`'s `mph_expand` are two
    rules for one token, and only the second is byte-verified against a real
    (product, VIP) pair. Letting both fire would rewrite lox text twice.
    """
    p = wb_format.parse_segment(raw_seg)
    area = wb_format.area_for(p, zone)
    body = wb_format.to_speechify(p["body"], pil=pil, area=area, office=None,
                                  preamble=False)
    vip, applied, flagged = vip_format.to_vip(body)
    return vip, applied, flagged, p


def segments(raw):
    """Raw product -> [raw segment] with the WMO envelope removed but the UGC
    lines LEFT IN, because the zone codes live there."""
    return [s for s in wb_format.WMO_RE.sub("", raw).split("$$") if s.strip()]


def words_of(text):
    """Alignment tokens. `fa_align.clean_words` drops anything with no A-Z,
    so a bare number contributes no anchor -- count what will actually anchor.
    """
    return [w for w in text.split() if re.search(r"[A-Za-z]", w)]


def build(limit=None):
    c = sqlite3.connect(DB)
    dur = {}
    surv = Path(r"/home/wags/ctmp/wb_audio_survey.json")
    if surv.exists():
        for g in json.loads(surv.read_text(encoding="utf-8")):
            if "secs" in g:
                dur[g["digest"]] = g["secs"]

    rows = list(c.execute(
        "select t.digest, t.stem, t.office, t.pil, t.zone, t.klass, t.path, "
        "f.path from texts t join files f on t.digest = f.digest "
        "where t.status = 'ok' and f.ok = 1"))
    out, skipped = [], Counter()
    for dig, stem, office, pil, zone, klass, tpath, apath in rows:
        cls = (pil or stem[3:6])[:3].upper()
        if cls in EXCLUDE_CLASS:
            skipped["excluded class " + cls] += 1
            continue
        if not (tpath and apath and Path(tpath).exists()
                and Path(apath).exists()):
            skipped["file missing"] += 1
            continue
        secs = dur.get(dig)
        if not secs:
            skipped["no duration"] += 1
            continue
        raw = Path(tpath).read_text(encoding="utf-8", errors="replace")
        segs = segments(raw)
        if not segs:
            skipped["no segment"] += 1
            continue

        cand = []
        for i, s in enumerate(segs):
            txt, applied, flagged, p = seg_text(s, zone, pil, office)
            if txt:
                cand.append((i, txt, applied, flagged, p))
        if not cand:
            skipped["empty after strip"] += 1
            continue

        # zone stratum: the UGC code decides, full stop.
        pick, how = None, ""
        if klass == "zone" and zone:
            for item in cand:
                if zone in item[4]["codes"]:
                    pick, how = item, "ugc"
                    break
            if pick is None:
                skipped["zone not in any segment"] += 1
                continue
        else:
            # pil stratum: the segment whose word count is closest to the
            # recording at 2.4 wps, which is the middle of the measured
            # office range. Reported separately BECAUSE this is a judgement.
            tgt = secs * 2.4
            pick = min(cand, key=lambda it: abs(len(words_of(it[1])) - tgt))
            how = "wps" if len(cand) > 1 else "only"

        i, txt, applied, flagged, p = pick
        w = words_of(txt)
        out.append({
            "digest": dig, "stem": stem, "office": office, "pil": pil,
            "zone": zone, "klass": klass, "cls": cls, "audio": apath,
            "secs": secs, "seg": i, "nseg": len(segs), "how": how,
            "text": txt, "nwords": len(w),
            "wps": round(len(w) / secs, 3),
            "rules": [[n, s, k] for n, s, k in applied],
            "flags": [[n, x] for n, x in flagged],
        })
        if limit and len(out) >= limit:
            break
    return out, skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dump", help="print the derived text for one stem")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    pairs, skipped = build(a.limit)
    if a.dump:
        for p in pairs:
            if p["stem"] == a.dump:
                print(f"{p['stem']} {p['office']} zone={p['zone']} "
                      f"seg {p['seg']}/{p['nseg']} by {p['how']}  "
                      f"{p['secs']:.1f} s  {p['nwords']} words  "
                      f"{p['wps']:.2f} wps")
                print(f"rules: {p['rules']}   flags: {p['flags']}")
                print("-" * 70)
                print(p["text"])
                return 0
        print(f"no such stem among {len(pairs)} pairs")
        return 1

    print(f"{len(pairs)} (audio, verbatim text) pairs")
    for k, v in skipped.most_common():
        print(f"  skipped: {k:<28s} {v}")

    print("\nby stratum:")
    for kl in ("zone", "pil"):
        s = [p for p in pairs if p["klass"] == kl]
        if not s:
            continue
        wps = sorted(p["wps"] for p in s)
        print(f"  {kl:<5s} {len(s):>4d} files  {sum(p['secs'] for p in s)/60:5.1f} min  "
              f"{sum(p['nwords'] for p in s):>6d} words   wps "
              f"p10 {wps[len(wps)//10]:.2f}  p50 {wps[len(wps)//2]:.2f}  "
              f"p90 {wps[int(len(wps)*.9)]:.2f}")
        print(f"        offices: "
              f"{', '.join(f'{o}x{n}' for o, n in Counter(p['office'] for p in s).most_common())}")

    print("\nWORDS/SEC IS THE FREE GATE -- a wrong segment cannot land here.")
    bad = [p for p in pairs if not (WPS_LO <= p["wps"] <= WPS_HI)]
    print(f"  outside {WPS_LO}-{WPS_HI} wps: {len(bad)} of {len(pairs)}")
    for p in sorted(bad, key=lambda p: -abs(p["wps"] - 2.4))[:12]:
        print(f"    {p['stem']:<10s} {p['office']:<4s} {p['klass']:<5s} "
              f"seg {p['seg']}/{p['nseg']} {p['how']:<4s} "
              f"{p['secs']:6.1f} s {p['nwords']:5d} w  {p['wps']:6.2f} wps")

    print("\nby product class (kept):")
    for k, n in Counter(p["cls"] for p in pairs).most_common():
        s = [p for p in pairs if p["cls"] == k]
        wps = sorted(p["wps"] for p in s)
        print(f"  {k:<5s} {n:>4d}   median {wps[len(wps)//2]:.2f} wps")

    print("\nvip_format rules fired across the corpus:")
    hits = Counter()
    stat = {}
    for p in pairs:
        for n, s, k in p["rules"]:
            hits[n] += k
            stat[n] = s
    for n, k in hits.most_common():
        print(f"  {n:<14s} [{stat[n]}] x{k}")
    fl = Counter(n for p in pairs for n, _x in p["flags"])
    print(f"  flags: {dict(fl) or 'none'}")

    keep = [p for p in pairs if WPS_LO <= p["wps"] <= WPS_HI]
    MANIFEST.write_text(json.dumps(keep, indent=1), encoding="utf-8")
    print(f"\n{len(keep)} pairs pass the wps gate -> {MANIFEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
