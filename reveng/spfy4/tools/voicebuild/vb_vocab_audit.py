#!/usr/bin/env python3
"""Which WORDS in the ASR-derived text did Whisper invent?

285 of her 302 recordings carry ASR labels at ~6.1% phone error, and that error
is not spread evenly -- ASR fails on the same word the same way every time, so
a handful of systematic mistakes account for a large share of it. Fixing one
word globally repairs every recording containing it, which is far cheaper than
auditing 345,422 units by ear.

THE REFERENCE VOCABULARY is CRS itself: words that appear in the routes with
KNOWN-GOOD text (product and cli_template), plus jill's own recorded vocabulary
from her `ckls` chunk. A word in the ASR text that appears nowhere in either,
and rarely in the ASR text itself, is a candidate invention.

⚠ RARE IS NOT WRONG. Place names are rare and correct; weather text is full of
them. So this RANKS, it does not decide -- the output is a work list, and the
listening test is what settles each one.

    python vb_vocab_audit.py --top 60
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

AUDIO = REPO / "reveng" / "en-US" / "donnart" / "output" / "audio"
ROUTES = DATA / "vb_donna_routes.json"
_W = re.compile(r"[a-z']+")


def words(s):
    return _W.findall(s.lower())


def jill_vocab():
    """Every word vendor jill was recorded saying, from her ckls anchors."""
    import vb_ckls as CK
    vin = V.Riff(V.read_encoded(L.VOICES["jill"] / "jill.vin"))
    blob = vin.get(b"ckls")
    out = set()
    if blob is None:
        return out
    for gname, recs in CK.decode_ckls(blob):
        if "WORD" not in gname.upper():
            continue
        for tok, _ss, _se, _fn in recs:
            if tok:
                out.update(words(tok))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=60)
    ap.add_argument("--max-count", type=int, default=8,
                    help="only flag words this rare in the ASR text; a common "
                         "word is either right or a systematic error worth "
                         "seeing separately")
    ap.add_argument("--json", default=str(DATA / "vb_vocab_suspects.json"))
    a = ap.parse_args()

    # ⚠ KEY ON `file`, NOT `stem`. The routes' `stem` is the bare AFOS PIL
    # ("WBCHWRSBY") while the audio is named for the whole file
    # ("akq_20041105142259_WBCHWRSBY"). Keying on `stem` matched nothing and
    # the audit reported 0 ASR recordings -- which reads like "no ASR text
    # exists" rather than "the join failed".
    routes = {}
    if ROUTES.is_file():
        r = json.loads(ROUTES.read_text(encoding="utf-8"))
        rows = r if isinstance(r, list) else list(r.values())
        for x in rows:
            if isinstance(x, dict) and x.get("file"):
                routes[Path(str(x["file"])).stem] = x

    trusted, asr = Counter(), Counter()
    asr_where = defaultdict(list)
    n_asr = n_trust = 0
    for p in sorted(AUDIO.glob("*.txt")):
        if p.stem.startswith("rvc_"):
            continue
        route = ""
        info = routes.get(p.stem)
        if isinstance(info, dict):
            route = str(info.get("route", ""))
        elif isinstance(info, str):
            route = info
        ws = words(p.read_text(encoding="utf-8", errors="replace"))
        if not ws:
            continue
        if route.startswith("asr"):
            n_asr += 1
            asr.update(ws)
            for w in set(ws):
                asr_where[w].append(p.stem)
        else:
            n_trust += 1
            trusted.update(ws)

    print(f"{n_trust} recordings with trusted text ({sum(trusted.values()):,} "
          f"words, {len(trusted):,} distinct)")
    print(f"{n_asr} recordings with ASR text ({sum(asr.values()):,} words, "
          f"{len(asr):,} distinct)")
    if not n_asr:
        print("no ASR-routed recordings found -- check the routes file",
              file=sys.stderr)
        return 1

    jv = jill_vocab()
    print(f"jill's recorded vocabulary: {len(jv):,} words")

    # ⚠ THE REFERENCE HAS TO KNOW WEATHER ENGLISH. Trusted text (512 words)
    # plus jill (954) does not, so the first run flagged `cumberland`,
    # `harrisburg`, `humidity` and `barometric` as suspicious -- all obviously
    # correct. `vb_corpus.json` is 82,936 rows of real NWS product text: the
    # right vocabulary for this domain, place names included.
    cv = Counter()
    cp = DATA / "vb_corpus.json"
    if cp.is_file():
        for row in json.loads(cp.read_text(encoding="utf-8"))["rows"]:
            cv.update(words(row.get("text", "")))
        print(f"CRS corpus vocabulary: {len(cv):,} words "
              f"({sum(cv.values()):,} tokens)")

    known = set(trusted) | jv | set(cv)
    sus = [(w, c) for w, c in asr.items()
           if w not in known and c <= a.max_count]
    sus.sort(key=lambda x: (-x[1], x[0]))
    print(f"\n{len(sus):,} distinct words appear ONLY in the ASR text "
          f"(not in trusted text, not in jill's vocabulary)")
    print(f"  they account for {sum(c for _w, c in sus):,} tokens of "
          f"{sum(asr.values()):,} ({100.0*sum(c for _w,c in sus)/sum(asr.values()):.2f}%)")

    print(f"\n  {'word':<22s} {'n':>4s}  recordings")
    for w, c in sus[:a.top]:
        where = ",".join(asr_where[w][:3])
        more = f" +{len(asr_where[w])-3}" if len(asr_where[w]) > 3 else ""
        print(f"  {w:<22s} {c:4d}  {where}{more}")

    # Also surface COMMON unknown words separately: those are the systematic
    # errors, where one fix repairs many recordings.
    common = [(w, c) for w, c in asr.items()
              if w not in known and c > a.max_count]
    common.sort(key=lambda x: -x[1])
    if common:
        print(f"\n⭐ COMMON words absent from every trusted source "
              f"({len(common)}) -- one fix each repairs many recordings:")
        for w, c in common[:25]:
            print(f"  {w:<22s} {c:4d}  in {len(asr_where[w])} recordings")

    Path(a.json).write_text(json.dumps({
        "rare": [{"word": w, "count": c, "recordings": asr_where[w]}
                 for w, c in sus],
        "common": [{"word": w, "count": c, "recordings": asr_where[w]}
                   for w, c in common],
    }, indent=1), encoding="utf-8")
    print(f"\nwrote {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
