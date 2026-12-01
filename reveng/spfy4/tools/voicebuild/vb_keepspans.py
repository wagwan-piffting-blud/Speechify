#!/usr/bin/env python3
"""Emit the `--compress` keep-span list: the audio the inventory actually needs.

Pairs with `spfy_vb_build --compress`. Each line is

    stem<TAB>lo_ms<TAB>hi_ms

in RECORDING-relative milliseconds. Times, not uids: a uid is an artefact of the
build that is about to change, a time is the same in every build of the same
corpus, so one list survives a rebuild.

A unit is kept if the DP ever picked it (`vb_pickmap.py`) OR it is needed to hold
its preselection group at `--floor`. Picks decide WHICH candidates survive; the
floor decides that the CONTEXT survives at all, which is what leaves a pool for
text the sample never reached.

⚠ THE TRAILING MARGIN IS LOAD-BEARING. WSOLA reads past a unit's last sample;
`vb_compact --pad-ms 8` instead of 20 changed all three demo renders. The pad is
baked in here because the builder emits exactly what this file says.

⭐ `--keep-words` IS THE EXCEPTION LIST, and it exists because the sample is not
the vocabulary. `tornado` has 13 anchors in this corpus and 1,588 held-out Brown
lines touch NONE of them, so the cut left the word as loose half-phones and it
came out rough while everything the sample did reach was fine. Naming a token
keeps every unit of every anchor for it, picked or not -- 214 units, 0.09 MB for
`tornado`. Use it for the words the voice EXISTS to say.

⚠ CHUNK BASES COME FROM THE indx OFFSETS. A recording's chunks are written back
to back, so chunk_base_ms = (offs[chunk] - offs[first chunk of stem]) / 8. That
holds for an UNCOMPRESSED source voice; deriving spans from an already
compressed one would compound the rebasing.

    py vb_keepspans.py --voice /home/wags/ctmp/crsmara_pk1618 \\
        --picks /home/wags/ctmp/picks_heldout.json --floor 8 \\
        --out /home/wags/ctmp/keep8.tsv
"""
import argparse
import json
import os
import re
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_prsl as P     # noqa: E402
import vb_ckls as CK    # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BPMS = 8


def resolve(spec):
    if not L.VOICES:
        L.VOICES = L.discover()
    d = L.VOICES.get(spec)
    if d is not None:
        return Path(d), spec
    p = Path(spec)
    vins = sorted(p.glob("*.vin"))
    if not vins:
        raise SystemExit(f"{spec}: not a registry voice and no .vin inside")
    return p, vins[0].stem


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--picks", required=True)
    ap.add_argument("--floor", type=int, default=8,
                    help="candidates kept for a context the demand sample "
                         "actually visits")
    ap.add_argument("--demand", default=None,
                    help="JSON {prsl key: request count} from vb_demandmap.py. "
                         "Without it every context gets --floor, which spends "
                         "the budget on contexts speech never reaches")
    ap.add_argument("--cold-floor", type=int, default=3,
                    help="floor for a context the demand sample never visited. "
                         "⚠ unseen is not never -- this is a risk dial")
    ap.add_argument("--pad-ms", type=int, default=20,
                    help="trailing margin for WSOLA; 8 was measured to be too "
                         "little")
    ap.add_argument("--lead-ms", type=int, default=5)
    ap.add_argument("--merge-gap", type=int, default=40,
                    help="join two kept spans closer than this; the bytes "
                         "saved by splitting are not worth the extra seam")
    ap.add_argument("--no-whole-words", action="store_true",
                    help="do not round kept spans out to whole ckls _WORD_ / "
                         "_SYL_ anchors. ⚠ the builder drops any anchor "
                         "containing a withheld unit, so without this _WORD_ "
                         "collapses (39,951 -> 8,624 measured) and words stop "
                         "being taken whole")
    ap.add_argument("--keep-words-max", type=int, default=0,
                    help="keep at most N anchors per protected token (0 = all)."
                         " All is ruinous for a common word: the 164 recorded "
                         "city words cost +100,532 units unpaired, 89.2 -> "
                         "112.5 MB.")
    ap.add_argument("--keep-phrases", default=None,
                    help="file of multi-word PHRASES, one per line, kept as "
                         "contiguous runs. Word anchors alone do not fix "
                         "prosody ACROSS words -- each word is a good unit and "
                         "the contour between them belongs to nobody.")
    ap.add_argument("--keep-phrase-max", type=int, default=6,
                    help="max runs kept per phrase")
    ap.add_argument("--keep-phrase-synth", action="store_true",
                    help="let a phrase the corpus has NO real recording of be "
                         "protected from a synthetic one. Off by default "
                         "because preferring a synthetic rendition over the "
                         "speaker's own throws away the contour this flag "
                         "exists to keep -- on crstom that once preserved a "
                         "1.15x-stretched ST2 'the national weather service' "
                         "and it shipped audibly wrong. Turn it on when the "
                         "phrase was COMMISSIONED because the corpus lacks it: "
                         "the real pass still wins every phrase it can reach, "
                         "and only the leftovers are offered to synthetic")
    ap.add_argument("--keep-words", default=None,
                    help="comma list, or a path to a file of one token per "
                         "line. Every unit of every _WORD_/_SYL_ anchor for "
                         "these tokens is kept whether or not the demand "
                         "sample picked it, so the word stays available WHOLE "
                         "instead of being spliced out of half-phones. "
                         "Matched case-insensitively against the ckls token")
    ap.add_argument("--rvc-prefix", default="st2")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    keep_phrases = []
    if a.keep_phrases:
        _p = Path(a.keep_phrases)
        _txt = _p.read_text(encoding="utf-8") if _p.exists() else a.keep_phrases
        for _ln in _txt.splitlines():
            _ln = _ln.split("#")[0].strip().lower()
            if _ln:
                keep_phrases.append(" ".join(_ln.split()))

    keep_words = set()
    if a.keep_words:
        src = Path(a.keep_words)
        text = src.read_text(encoding="utf-8") if src.exists() else a.keep_words
        # ⚠ Comments go BEFORE the comma split, not after: a `#` line that
        # contains a comma otherwise breaks into fragments that no longer
        # start with `#` and get taken for tokens.
        body = "\n".join(l for l in text.splitlines()
                         if not l.lstrip().startswith("#"))
        keep_words = {w.strip().lower()
                      for w in body.replace(",", "\n").splitlines() if w.strip()}

    d, stem = resolve(a.voice)
    vin = V.Riff(V.read_encoded(d / f"{stem}.vin"))
    ver, ud = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])

    def u16(nm):
        o = off[nm]
        return (raw[:, o].astype(np.int64) | (raw[:, o + 1].astype(np.int64) << 8))

    fi, lp, dur = u16("file_idx"), u16("local_pos"), u16("dur_like")

    vdb = V.Riff(V.read_encoded(d / f"{stem}8.vdb"))
    ix = vdb.get(b"indx")
    cnt = struct.unpack_from("<I", ix, 0)[0]
    p, offs, names = 4, [], []
    for _ in range(cnt):
        offs.append(struct.unpack_from("<I", ix, p)[0])
        p += 4
        nl = struct.unpack_from("<H", ix, p)[0]
        p += 2
        names.append(ix[p:p + nl].decode("latin-1", "replace"))
        p += nl
    data_n = len(vdb.get(b"data"))

    # chunk -> (stem, base_ms within that stem), and the stem's total length
    first_off, rec_len = {}, {}
    for i, nm in enumerate(names):
        if not nm:
            continue
        s = nm.split("~")[0]
        if s not in first_off:
            first_off[s] = offs[i]
        end = offs[i + 1] if i + 1 < len(offs) else data_n
        rec_len[s] = max(rec_len.get(s, 0), (end - first_off[s]) // BPMS)
    base_ms = np.zeros(len(names), dtype=np.int64)
    stem_of = []
    for i, nm in enumerate(names):
        s = nm.split("~")[0] if nm else ""
        stem_of.append(s)
        if s:
            base_ms[i] = (offs[i] - first_off[s]) // BPMS

    picks = json.load(open(a.picks, encoding="utf-8"))
    keep = np.zeros(n, dtype=bool)
    for u in picks:
        u = int(u)
        if 0 <= u < n:
            keep[u] = True
    n_pick = int(keep.sum())

    cb = vin.get(b"ckls")
    ckls = CK.decode_ckls(cb) if cb else []

    # ⭐ NAMED WORDS SURVIVE WHOLE, PICKED OR NOT. Rounding below only protects
    # a word the demand sample happened to ask for, and the sample is general
    # prose: `tornado` has 13 anchors in this corpus and the Brown lines touch
    # NONE of them, so the cut left it as loose half-phones to splice. A word
    # the voice exists to say is not something to leave to a sample -- this
    # keeps every unit of every anchor for the listed tokens, which is what
    # keeps the _WORD_ record alive for anchor_score.c to offer whole.
    if keep_words:
        # ⛔ CAP THE ANCHORS PER TOKEN. Without a cap this keeps EVERY anchor a
        # token has, which is fine for `tornado` (13) and ruinous for an
        # ordinary word that happens to be part of a place name: protecting the
        # 164 recorded city words cost 21,008 anchors and +100,532 units, and
        # took the voice from 89.2 MB to 112.5 MB. The selector needs a HANDFUL
        # of instances to offer a word whole, not thousands -- past a few, extra
        # anchors buy variety the demand sample never asked for.
        kept_tok, kw_units, capped = Counter(), 0, 0
        for name, recs in ckls:
            if name not in ("_WORD_", "_SYL_"):
                continue
            for tok, ss, se, _fn in recs:
                t = str(tok).strip().lower()
                if t not in keep_words:
                    continue
                if a.keep_words_max and kept_tok[t] >= a.keep_words_max:
                    capped += 1
                    continue
                ss, se = int(ss), min(int(se), n - 1)
                if se < ss or ss >= n:
                    continue
                kw_units += int((~keep[ss:se + 1]).sum())
                keep[ss:se + 1] = True
                kept_tok[t] += 1
        miss = sorted(keep_words - set(kept_tok))
        print(f"  --keep-words: {sum(kept_tok.values())} anchor(s) over "
              f"{len(kept_tok)} token(s), +{kw_units:,} units"
              + (f", {capped:,} beyond the cap of {a.keep_words_max}"
                 if capped else "")
              + (f"   ⚠ NO ANCHOR: {', '.join(miss[:40])}"
                 f"{' …' if len(miss) > 40 else ''}" if miss else ""))

    # ⭐ PHRASES, NOT JUST WORDS. "The National Weather Service" reads wrong when
    # the four words are selected independently: each is a fine unit and the
    # PROSODY across them is nobody's. Keeping the span from the first word's
    # start to the last word's end preserves the run CONTIGUOUSLY, so the
    # selector can emit it with no join inside it at all.
    #
    # Matched over each recording's own _WORD_ anchors in span order, so a run
    # only counts when the words really were consecutive in that recording.
    if keep_phrases:
        by_file = defaultdict(list)
        for name, recs in ckls:
            if name != "_WORD_":
                continue
            for tok, ss, se, fn in recs:
                by_file[str(fn)].append((int(ss), int(se),
                                         str(tok).strip().lower()))
        # ⛔ REAL RECORDINGS FIRST, ALWAYS. Taking whatever run turns up in span
        # order will happily protect a StyleTTS2 rendition of the phrase, which
        # is the opposite of the point: this flag exists to preserve the
        # SPEAKER'S OWN contour across the words. On crstom that mistake kept a
        # 1.15x-stretched synthetic "the national weather service" and the
        # phrase came out audibly wrong in a build that verified 46/0.
        #
        # A real stem is <office>_<timestamp>_<product>; anything else is
        # synthetic. Same rule as spfy_vb_stem_is_synth in the builder.
        def _is_real(fn):
            return bool(re.match(r"^[a-z]{3}_\d{8,}", str(fn)))

        ph_hits, ph_units = Counter(), 0
        ph_synth = 0
        ph_from_synth = Counter()

        def _scan(want_real, allow):
            """One pass over the files, either the real ones or the synthetic.

            `allow(phrase)` decides whether this pass may protect a phrase, so
            the real pass takes everything it can and the synthetic pass is
            offered only what the real one could not reach.
            """
            nonlocal ph_units, ph_synth
            for fn, items in sorted(by_file.items()):
                if _is_real(fn) != want_real:
                    continue
                items.sort()
                toks = [t for _s, _e, t in items]
                for phrase in keep_phrases:
                    pw = phrase.split()
                    if not pw:
                        continue
                    for i in range(len(toks) - len(pw) + 1):
                        if toks[i:i + len(pw)] != pw:
                            continue
                        if a.keep_phrase_max and \
                                ph_hits[phrase] >= a.keep_phrase_max:
                            break
                        if not allow(phrase):
                            ph_synth += 1
                            continue
                        ss = items[i][0]
                        se = min(items[i + len(pw) - 1][1], n - 1)
                        if se < ss or ss >= n:
                            continue
                        ph_units += int((~keep[ss:se + 1]).sum())
                        keep[ss:se + 1] = True
                        ph_hits[phrase] += 1
                        if not want_real:
                            ph_from_synth[phrase] += 1

        _scan(True, lambda _p: True)
        # ⭐ THE FALLBACK, AND WHY IT IS NARROW. The rule above is right
        # whenever a real run exists: protecting a synthetic rendition of a
        # phrase the speaker actually says throws away the speaker's own
        # contour. But a phrase the corpus has never recorded has no real run
        # to prefer -- "quarter size hail" appears ZERO times in either CRS
        # corpus, which is precisely why carriers for it were commissioned.
        # Refusing there protects nothing and leaves the words to be spliced
        # out of half-phones, which is the defect being fixed.
        #
        # So the synthetic pass is offered ONLY phrases the real pass could not
        # reach, and the phrases it took are named in the output rather than
        # folded into a count.
        if a.keep_phrase_synth:
            _scan(False, lambda p: ph_hits[p] == 0)
        missp = [p for p in keep_phrases if not ph_hits[p]]
        if ph_from_synth:
            print(f"  ⚠ {len(ph_from_synth)} phrase(s) protected from "
                  f"SYNTHETIC audio because the corpus has no real recording "
                  f"of them: "
                  + "; ".join(sorted(ph_from_synth)[:8])
                  + (" ..." if len(ph_from_synth) > 8 else ""))
        print(f"  --keep-phrases: {sum(ph_hits.values())} run(s) over "
              f"{len(ph_hits)} phrase(s), +{ph_units:,} units"
              + (f", {ph_synth:,} synthetic run(s) refused" if ph_synth else "")
              + (f"   ⚠ NOT FOUND: {'; '.join(missp)}" if missp else ""))

    # ⭐ ROUND THE PICKS OUT TO WHOLE WORDS, NOT THE FLOOR TOP-UP. The builder
    # drops any ckls anchor containing a withheld unit, so a word cut in half
    # stops being available whole -- _WORD_ 39,951 -> 8,624 without this. But
    # rounding the FLOOR units too costs 146,657 extra units and 139.0 MiB: a
    # top-up unit is there to be a half-phone candidate, not a word.
    if not a.no_whole_words:
        grown = 0
        for name, recs in ckls:
            if name not in ("_WORD_", "_SYL_"):
                continue
            for _tok, ss, se, _fn in recs:
                ss, se = int(ss), int(se)
                if se < ss or ss >= n:
                    continue
                se = min(se, n - 1)
                if keep[ss:se + 1].any() and not keep[ss:se + 1].all():
                    grown += int((~keep[ss:se + 1]).sum())
                    keep[ss:se + 1] = True
        print(f"  whole-word rounding added {grown:,} units "
              f"-> KEEP {int(keep.sum()):,} ({100.0 * keep.mean():.1f}%)")

    synth = np.array([stem_of[int(f)].startswith((a.rvc_prefix, "rvc_"))
                      if int(f) < len(stem_of) else False for f in fi])
    prsl = P.decode_prsl(vin.get(b"prsl")) if vin.get(b"prsl") else []
    demand = None
    if a.demand:
        demand = {int(k): int(v) for k, v in
                  json.load(open(a.demand, encoding="utf-8")).items()}
        vis = sum(1 for k, _c in prsl if demand.get(int(k), 0))
        print(f"  demand: {vis:,} of {len(prsl):,} stored groups visited "
              f"({100.0 * vis / max(len(prsl), 1):.1f}%) -> floor {a.floor}; "
              f"the rest -> {a.cold_floor}")
    added = 0
    for _key, cands in prsl:
        cs = [int(u) for u in cands if 0 <= int(u) < n]
        fl = a.floor
        if demand is not None and demand.get(int(_key), 0) == 0:
            fl = a.cold_floor
        have = sum(1 for u in cs if keep[u])
        if have >= fl:
            continue
        for u in sorted((u for u in cs if not keep[u]),
                        key=lambda z: (1 if synth[z] else 0, z)):
            keep[u] = True
            added += 1
            have += 1
            if have >= fl:
                break
    print(f"{stem}: {n:,} units   picked {n_pick:,}   +floor {a.floor} "
          f"{added:,}   KEEP {int(keep.sum()):,} "
          f"({100.0 * keep.mean():.1f}%)")

    spans = defaultdict(list)
    for u in np.flatnonzero(keep):
        c = int(fi[u])
        if c >= len(stem_of) or not stem_of[c]:
            continue
        s = stem_of[c]
        t0 = int(base_ms[c]) + int(lp[u]) - a.lead_ms
        t1 = int(base_ms[c]) + int(lp[u]) + int(dur[u]) + a.pad_ms
        spans[s].append((max(0, t0), min(t1, rec_len.get(s, t1))))

    total_ms, out_n = 0, 0
    with open(a.out, "w", encoding="utf-8") as f:
        for s in sorted(spans):
            v = sorted(spans[s])
            merged = [list(v[0])]
            for lo, hi in v[1:]:
                if lo - merged[-1][1] <= a.merge_gap:
                    merged[-1][1] = max(merged[-1][1], hi)
                else:
                    merged.append([lo, hi])
            for lo, hi in merged:
                if hi > lo:
                    f.write(f"{s}\t{lo}\t{hi}\n")
                    total_ms += hi - lo
                    out_n += 1
    print(f"  {out_n:,} span(s) over {len(spans):,} recordings, "
          f"{total_ms / 1000.0:,.0f}s = {total_ms * BPMS / 1e6:.1f} MB "
          f"({total_ms * BPMS / 1048576:.1f} MiB)")
    print(f"  wrote {a.out}")
    print(f"  build with: spfy_vb_build ... --compress {a.out}")


if __name__ == "__main__":
    main()
