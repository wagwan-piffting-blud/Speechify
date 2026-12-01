#!/usr/bin/env python3
"""Build the hand-adjudication harness for the 904 ambiguous captures.

The statistics failed three times, for three diagnosed reasons, and the reason
they failed is exactly why a human succeeds cheaply: candidates agree over
~2000 words and differ over ~9, so a listener needs a few seconds at the right
moment, not a whole file.

This produces, per capture:
  * an audio snippet CUED to the divergence, not the start of the file
  * the 2-3 competing variants of ONLY that span
  * a keyboard-driven page that records one keypress per decision

⭐ CANDIDATES ARE COLLAPSED BY THEIR SPAN, not by product id. Six issuances
that read identically at the divergence are ONE choice, and picking it narrows
the set without pretending to have identified a single issuance. A decision
therefore always means "the broadcast said THIS", which is what the ear can
actually attest to -- never "it was issuance #4", which it cannot.

Cue timing comes from the Whisper segment timestamps, by locating the shared
words immediately BEFORE the divergence. Where that match is poor the audio
probably does not contain the divergence at all (transmitter cuts speak a
fraction of the product), and the card is flagged rather than silently cued to
a meaningless offset.

    python wb_review_build.py --limit 20      # smoke test
    python wb_review_build.py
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
from paths import (REPO, TOOLS, HERE, DATA, SCRATCH, CRS, BUILD,  # noqa: F401
                   SYNTH_EXE, ensure)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(HERE))
TOOLS = TOOLS
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "spfy4m"))

VALSET = SCRATCH / r"wb_valset.json"
SPLIT = CRS / "wayback_by_speaker" / "split.json"
OUT = SCRATCH / r"wb_review"
SNIPS = OUT / "snips"

LEAD_IN = 3.0        # seconds of shared context before the divergence
SNIP_LEN = 16.0
CTX_WORDS = 8        # shared words used to locate the cue
# The span shown is trimmed to where the candidates RE-CONVERGE, capped by
# SPAN_AFTER. Showing a fixed 26 words meant most of every row was text the
# options agreed on, which is exactly the material that carries no decision.
SPAN_BEFORE, SPAN_AFTER, SPAN_MIN = 4, 18, 6


def speakers():
    """audio path (lowercased) -> speaker label."""
    if not SPLIT.is_file():
        return {}
    d = json.loads(SPLIT.read_text(encoding="utf-8"))
    out = {}
    for spk, rows in d.items():
        for r in rows:
            p = r.get("path")
            if p:
                out[p.lower()] = spk
    return out


def norm(ws):
    """Product words -> ASR-comparable tokens. '...' is a phrase separator."""
    return [t for w in ws for t in re.findall(r"[a-z0-9]+", w.lower())]


def spoken_window(cand, heard, probe=8):
    """(start, end) of the part of `cand` this recording actually speaks.

    ⚠ WITHOUT THIS THE WHOLE TOOL AIMS AT THE WRONG PLACE. A transmitter reads
    only its own zone out of a multi-zone product: CWFAKQ carries the synopsis
    plus a dozen zones, and transmitter HE2 speaks just "Chesapeake Bay from
    Smith Point to New Point Comfort". The first divergence BETWEEN PRODUCTS
    sits in the synopsis, which HE2 never broadcasts -- so cueing to it asks
    the listener to judge audio that does not exist, and 43 of 60 cards came
    back "cannot locate".

    Anchors on the transcript's opening and closing words instead, so the
    divergence search is confined to material that was actually spoken.
    """
    cn = norm(cand)
    if not cn or not heard:
        return 0, len(cand)
    idx = {}
    for i, w in enumerate(cn):
        idx.setdefault(w, []).append(i)

    def best_pos(probe_words):
        cnt = {}
        for k, w in enumerate(probe_words):
            for i in idx.get(w, ()):
                p = i - k
                if p >= 0:
                    cnt[p] = cnt.get(p, 0) + 1
        if not cnt:
            return None, 0
        p = max(cnt, key=cnt.get)
        return p, cnt[p] / max(len(probe_words), 1)

    s, s_conf = best_pos(heard[:probe])
    e, e_conf = best_pos(heard[-probe:])
    if s is None:
        return 0, len(cand), 0.0
    start = s
    end = (e + probe) if e is not None and e > s else len(cn)
    # map normalised indices back onto the original word list, conservatively
    ratio = len(cand) / max(len(cn), 1)
    return (max(0, int(start * ratio) - 2),
            min(len(cand), int(end * ratio) + 2),
            min(s_conf, e_conf if e is not None else s_conf))


def first_divergence(cands, lo=0, hi=None):
    """First word position in [lo, hi) where the candidates disagree."""
    n = min(len(c) for c in cands)
    hi = n if hi is None else min(hi, n)
    for i in range(max(0, lo), hi):
        w = cands[0][i]
        if any(c[i] != w for c in cands[1:]):
            return i
    return None


def timed_words(segments):
    """[(word, seconds)] with times interpolated inside each segment.

    Whisper segments here carry no word-level timestamps, but a segment is a
    contiguous stretch of speech, so distributing its words evenly across its
    own span is accurate to well within the LEAD_IN we cue with.
    """
    out = []
    for s in segments:
        ws = str(s.get("text", "")).lower().split()
        if not ws:
            continue
        t0, t1 = float(s.get("start", 0.0)), float(s.get("end", 0.0))
        step = (t1 - t0) / len(ws) if t1 > t0 else 0.0
        for k, w in enumerate(ws):
            out.append((w.strip(".,;:!?\"'"), t0 + k * step))
    return out


def cue_time(segments, context):
    """(seconds, confidence) for where `context` is spoken.

    ⚠ The first version scored the context against WHOLE SEGMENTS and only 20%
    of cards came out `high`. A segment is 10-25 words and the context is 8, so
    even a perfect hit scored ~0.4 on a ratio that divides by combined length --
    the metric was punishing the match for the segment's other words. Sliding a
    window of the context's own length over the word stream removes that, and
    is also what "where in the audio" actually means.
    """
    tw = timed_words(segments)
    if not tw or not context:
        return 0.0, "none"
    # ⚠ NWS products separate phrases with '...', so splitting the product on
    # whitespace yields blobs like 'OF...CAMBRIDGE...PRINCESS' that can never
    # equal an ASR word. Re-tokenise on word characters. Getting this wrong
    # sent cue confidence to 51/60 `none` and looked like "the audio does not
    # contain the split" rather than "the comparison was impossible".
    ctx = re.findall(r"[a-z0-9]+", " ".join(context).lower())[-CTX_WORDS:]
    if not ctx:
        return 0.0, "none"
    n = len(ctx)
    words = [w for w, _t in tw]
    best_s, best_i = 0.0, 0
    for i in range(max(1, len(words) - n + 1)):
        win = words[i:i + n]
        hit = sum(1 for a, b in zip(ctx, win) if a == b)
        # unordered credit too, so one ASR slip does not zero the window
        loose = len(set(ctx) & set(win)) / n
        s = 0.65 * (hit / n) + 0.35 * loose
        if s > best_s:
            best_s, best_i = s, i
    end_i = min(best_i + n, len(tw)) - 1
    t = tw[end_i][1] if tw else 0.0
    conf = "high" if best_s >= 0.55 else ("low" if best_s >= 0.30 else "none")
    return max(0.0, t - LEAD_IN), conf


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    from wb_match import sidecar_for
    from wb_resolve import load_cache, candidates, wayback_dt
    from spfy4m.vip_dict import broadcast_body
    from spfy4m import vip_dict as vd

    listings, texts = load_cache()
    data = json.loads(VALSET.read_text(encoding="utf-8"))
    spk = speakers()
    amb = [r for r in data["all"] if r["pairing"] == "ambiguous"]
    if a.limit:
        amb = amb[:a.limit]
    print(f"{len(amb)} ambiguous captures; speaker labels for {len(spk)}")

    cache = {}

    def words_of(pid):
        if pid not in cache:
            raw = texts.get(pid)
            cache[pid] = None if raw is None else \
                vd.apply(broadcast_body(raw))[0].split()
        return cache[pid]

    SNIPS.mkdir(parents=True, exist_ok=True)
    cards, jobs = [], []
    stat = Counter()

    for r in amb:
        sc = sidecar_for(r["audio"])
        if not sc.is_file():
            stat["no_transcript"] += 1
            continue
        tr = json.loads(sc.read_text(encoding="utf-8"))

        pids = [p for _e, p in candidates(
            listings, r["office"], r["pil"],
            wayback_dt(r["timestamp"])) if words_of(p)]
        if len(pids) < 2:
            stat["single_candidate"] += 1
            continue

        # collapse candidates that are byte-identical overall
        by_text = {}
        for p in pids:
            by_text.setdefault(" ".join(words_of(p)), []).append(p)
        uniq = list(by_text.items())
        if len(uniq) < 2:
            stat["all_identical"] += 1
            continue

        cands = [t.split() for t, _ in uniq]
        heard = re.findall(r"[a-z0-9]+", (tr.get("text") or "").lower())
        lo, hi, anchor = spoken_window(cands[0], heard)
        div = first_divergence(cands, lo, hi)
        if div is None:
            # The candidates read IDENTICALLY over everything this recording
            # speaks. Nothing to adjudicate, and nothing lost: whichever
            # issuance it was, the text for THIS audio is the same.
            stat["identical_where_spoken"] += 1
            continue
        stat[f"anchor_{'ok' if anchor >= 0.4 else 'weak'}"] += 1

        # How far past the split do the candidates stay different? Cut the
        # span there so a row is mostly evidence rather than shared filler.
        end = div + SPAN_MIN
        for off in range(SPAN_MIN, SPAN_AFTER):
            here = {c[div + off] if div + off < len(c) else None
                    for c in cands}
            if len(here) == 1:
                break
            end = div + off + 1

        # collapse again, this time by the SPAN -- the thing the ear judges
        opts = {}
        for (_full, plist), wl in zip(uniq, cands):
            span = " ".join(wl[max(0, div - SPAN_BEFORE):end])
            opts.setdefault(span, []).extend(plist)
        if len(opts) < 2:
            stat["identical_at_divergence"] += 1
            continue

        # ⚠ Cue from the OPTION SPANS, not from the product's words before the
        # split. Earlier versions searched the transcript for product context,
        # which fails whenever the ASR wording drifts or the transmitter skips
        # material. The listener has to hear the SPAN itself, and the span of
        # whichever option is correct is, by definition, in this audio -- so
        # taking the best-matching span across options both locates the moment
        # and confirms the moment exists.
        t0, conf = 0.0, "none"
        for o_span in opts:
            t, c_ = cue_time(tr.get("segments") or [], o_span.split())
            rank = {"high": 2, "low": 1, "none": 0}
            if rank[c_] > rank[conf]:
                t0, conf = t, c_
            if conf == "high":
                break
        stat[f"cue_{conf}"] += 1

        dst = SNIPS / f"{r['digest'][:16]}.mp3"
        jobs.append((Path(r["audio"]), dst, t0))
        cards.append({
            "id": r["digest"], "office": r["office"], "stem": r["stem"],
            "pil": r["pil"], "timestamp": r["timestamp"],
            "speaker": spk.get(str(r["audio"]).lower(), "?"),
            "audio": f"snips/{dst.name}", "cue": round(t0, 2),
            "cue_conf": conf, "duration": tr.get("duration"),
            "lag_pick": r["product_id"],
            "n_issuances": len(pids),
            "shared_before": " ".join(
                cands[0][max(0, div - CTX_WORDS):div]),
            "options": [{"span": s, "pids": p} for s, p in opts.items()],
        })

    print("\nbuild outcome")
    for k, v in stat.most_common():
        print(f"  {k:24s} {v}")
    print(f"  {'cards built':24s} {len(cards)}")

    print(f"\ncutting {len(jobs)} snippets ...")
    with cf.ThreadPoolExecutor(12) as ex:
        ok = sum(1 for x in ex.map(cut, jobs) if x)
    print(f"  {ok}/{len(jobs)} written")

    cards = [c for c in cards if (OUT / c["audio"]).is_file()]
    n_opts = Counter(len(c["options"]) for c in cards)
    print(f"\nchoices per card: "
          + ", ".join(f"{k}:{v}" for k, v in sorted(n_opts.items())))
    print(f"speakers: "
          + ", ".join(f"{k}:{v}" for k, v in
                      Counter(c['speaker'] for c in cards).most_common()))

    (OUT / "cards.json").write_text(json.dumps(cards, indent=1),
                                    encoding="utf-8")
    print(f"\nwrote {OUT / 'cards.json'}  ({len(cards)} cards)")
    print("now run:  python wb_review.py")
    return 0




if __name__ == "__main__":
    sys.exit(main())
