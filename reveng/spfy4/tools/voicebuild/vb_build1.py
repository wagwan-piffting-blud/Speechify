#!/usr/bin/env python3
"""Step 1, rewritten: build our OWN indx and unit table from renders.

The shipped `build_voice_pipeline.step1_build_voice` cannot do this. It parses
TOM's VIN and VDB and swaps each recording's audio for a WAV of the same
filename, so it needs input that is a re-recording of Tom's own inventory.
This builds an inventory from arbitrary (wav, TextGrid) pairs instead.

⚠ THE PHONE LABELS COME FROM THE FE, NOT FROM MFA.

`english_us_arpa` has no `ax ix dx el en`. The engine's front end emits all
five constantly -- "the" is `dh ix`, "national" ends `n el`, and every
intervocalic /t/ is `dx`. A unit table labelled from MFA alone therefore
contains no unit any of those requests can match, and the selector would fall
back or fail for a large fraction of ordinary text.

So the two sources are used for what each is actually authoritative about:

    .fe sidecar   WHICH phones the engine produced   (phone truth)
    TextGrid      WHERE the boundaries fall          (timing truth)

They are aligned by Needleman-Wunsch over `_PHONE_NORM`-collapsed labels
(ax->ah, ix->ih, dx->t, el->l, en->n), which is the same collapse
`build_voice_pipeline` already applies when it compares inventories.

Every unit is a HALF-phone: each aligned interval yields an L and an R record.

    python vb_build1.py --wav-dir <dir> --tg-dir <dir> --voice jillrt
"""
import argparse
import audioop
import json
import os
import re
import struct
import sys
import wave
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_fe  # noqa: E402
import vb_prsl as P  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

TEMPLATE = "tom"          # supplies the chunks we do not yet generate
UNIT_VERSION = 100006     # 29-byte stride, same as the template

PHONE_NORM = {"ax": "ah", "ix": "ih", "dx": "t", "el": "l", "en": "n"}
SILENCE = {"", "sil", "sp", "spn", "silence", "<sil>", "<unk>"}
# Ceilings on a single half-phone, in ms. Measured against jill, not guessed:
# her longest non-pau unit tail sits in the low hundreds and her DP selects
# nothing over 250 ms, while silence legitimately runs long (she ships 31
# units over 1 s, all pau).
MAX_HALF_MS = 250
MAX_PAU_HALF_MS = 1500

# ⭐ `local_pos` is a u16 at unit record +0x06, so a unit more than 65,535 ms
# into its recording CANNOT be addressed. Jill's longest render is 8,657 ms and
# can never reach it. Donna's CRS broadcasts run to 253,116 ms, and clamping
# pinned 74,764 of her 345,422 units (21.64%) at 0xFFFF -- every one of them
# playing whatever audio sits at 65.535 s. That is the stutter, and the 21.64%
# matches vb_contig's 21.66% overlapping continuations to two decimals.
#
# So a long recording is SPLIT into chunks, each with its own indx entry, and
# local_pos restarts at 0 in each. THE AUDIO IS NOT TOUCHED OR COPIED: the data
# chunk stays one contiguous run and the extra indx entries simply point into
# the middle of it.
#
# ⚠ A boundary must land on a UNIT EDGE. `decode_unit_samples` clamps a unit's
# content to its recording (`if (nominal > rec_n - off) nominal = rec_n - off`,
# spfy_synth.c), so a unit straddling a boundary would be truncated to whatever
# is left of its chunk.
# ⚠ Chunk names must be UNIQUE. The engine resolves a unit's audio by NAME --
# feat.filename[file_idx] -> binary search of the VDB indx
# (spfy_vdb_lookup_by_name) -- so two entries sharing a name would collapse
# onto one offset.
#
# 60 s leaves 5.5 s of headroom for the boundary search to reach a unit edge.
CHUNK_MS = 60000
CHUNK_SEP = "~"           # no stem contains one, so a chunk name cannot collide

# ⭐ SPLIT AT GAPS TOO, for a different reason: audio nobody selected.
#
# The engine emits a uid+1 run as ONE contiguous read and only breaks it when
#     rn.local_pos > rp.local_pos + rp.dur_like + 64      (spfy_synth.c:5938)
# so a gap of 64 ms or less is swallowed into the block and PLAYED. Where our
# units fail to tile their recording -- `align()` drops MFA intervals the FE
# never paired with, and the surviving neighbours stay uid-contiguous across
# the hole -- the engine speaks whatever sits in the hole, mid-word.
#
# Measured: 3,084 such gaps, median 40 ms, p90 60 ms, 132 s of speech in total
# that no unit ever asked for. Vendor jill's entire inventory has 28, totalling
# 61 ms, none above 5 ms -- which is where the threshold comes from. A larger
# gap (5,101 of them) already breaks the run at the emitter, but the DP still
# prices it as a FREE same-recording join, so splitting those too makes the
# cost model and the concatenator agree.
#
# Giving the unit after a gap its own indx entry turns every one of these into
# a run break. The audio is untouched; only the indx gains entries.
GAP_SPLIT_MS = 5

# ⛔⛔ HOW CLOSELY A `.fe` MUST MATCH ITS `.seg` BEFORE ITS WORD SPANS ARE
# BELIEVED. The two are produced by different passes over what is supposed to
# be the same utterance; when they were not, donnaf0u shipped `tornado`
# anchors pointing at "...the shift..." and 92 of 792 recordings were wrong
# wholesale. The FE emits phrase-boundary pau the segmentation need not, so
# this is a sequence ratio and not equality. 0.80 separates the observed good
# recordings (≈1.0) from the bad ones (≈0.3) with room on both sides.
FE_SEG_MIN_RATIO = 0.80

_IVAL = re.compile(r"intervals \[\d+\]:\s*xmin = ([\d.]+)\s*xmax = ([\d.]+)\s*"
                   r'text = "([^"]*)"')


def phone_tier(path):
    """[(start_s, end_s, label)] from the phones tier of an MFA TextGrid."""
    txt = path.read_text(encoding="utf-8", errors="replace")
    cut = txt.find('name = "phones"')
    if cut < 0:
        return []
    return [(float(a), float(b), lab)
            for a, b, lab in _IVAL.findall(txt[cut:])]


def read_seg(path):
    """[(feat, lo_ms, mid_ms, hi_ms)] per phone, from vb_segcap's .seg.

    The engine's OWN half-phone placement, so there is no aligner, no ARPAbet
    round trip and no Needleman-Wunsch stage to mis-pair -- and the half
    boundary is where the engine actually split, not the midpoint guess
    `(lo + hi) // 2` that the TextGrid path has to make.

    Slots come two per phone, left then right. Both halves must carry the same
    phone; if they do not, the pairing has slipped and the phone is dropped
    rather than guessed at.
    """
    rows = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line or line[0] == "#":
            continue
        f = line.split()
        if len(f) < 7:
            continue
        ph, slot, s, e, rq, uf = (int(f[0]), int(f[1]), int(f[2]),
                                  int(f[3]), int(f[4]), int(f[5]))
        rows[(ph, slot)] = (s, e, rq, uf)
    # ⚠ POSITIONAL, NOT COMPACTED, AND PHRASE-SCOPED. `vb_spcap` recorded the
    # engine's slots in order and `slots[phone*2 + side]` indexes into that, so
    # a dropped phone must leave a HOLE (compacting shifted every later phone
    # and took the ctx cross-check from 100% to 67%). Slot numbers restart at 0
    # each phrase, so the global index is the phrase's slot offset plus its own
    # slot -- pairing by position in one flat sorted list straddles the
    # boundary whenever a phrase holds an odd number of slots.
    phrases = {}
    for (ph, slot) in rows:
        phrases[ph] = max(phrases.get(ph, -1), slot)
    offset, base = {}, 0
    for ph in sorted(phrases):
        offset[ph] = base
        base += phrases[ph] + 1
    # `ph_of` keeps the phone identity even where the unit is unusable: the FE
    # still asked for it, so its NEIGHBOURS' contexts must see it. Letting a
    # dropped phone read as pau corrupted the context of both its neighbours.
    out, bad = [None] * (base // 2), 0
    ph_of = [None] * (base // 2)
    for (ph, slot), (s0, e0, rq0, uf0) in sorted(rows.items()):
        if slot & 1:
            continue                     # right half is taken with its left
        g = (offset[ph] + slot) // 2
        if g >= len(out):
            continue
        if rq0 >= 0:
            ph_of[g] = rq0
        nxt = rows.get((ph, slot + 1))
        if nxt is None:
            bad += 1
            continue
        s1, e1, rq1, uf1 = nxt
        # Identity is the phone the FE ASKED FOR: one value per phone by
        # construction, whereas the two halves are independent DP slots whose
        # chosen units may carry different phones. Where the unit disagrees
        # with the request the AUDIO is not the labelled phone, so drop it --
        # that is the 0.3% jill also shows, not a systematic fault.
        if (rq0 < 0 or rq0 != rq1 or uf0 != rq0 or uf1 != rq0
                or s1 < e0 or e1 <= s0):
            bad += 1
            continue
        out[g] = (rq0, s0 // 8, e0 // 8, e1 // 8)
    return out, ph_of, bad


def norm(p):
    return PHONE_NORM.get(p, p)


def align(fe, mfa, min_frac=0.5):
    """Pair FE phones with MFA intervals. Returns [(fe_idx, mfa_idx)]."""
    n, m = len(fe), len(mfa)
    if not n or not m:
        return []
    a = [norm(p) for p in fe]
    b = [norm(re.sub(r"\d", "", lab).lower()) for _s, _e, lab in mfa]
    vowels = {"aa", "ae", "ah", "ao", "aw", "ay", "eh", "er", "ey",
              "ih", "iy", "ow", "oy", "uh", "uw"}

    def sim(x, y):
        if x == y:
            return 2
        if x in vowels and y in vowels:
            return 1
        if x and y and x not in vowels and y not in vowels:
            return 0
        return -1

    gap = -0.5
    prev = [gap * j for j in range(m + 1)]
    cur = [0.0] * (m + 1)
    bt = [[0] * (m + 1) for _ in range(n + 1)]
    for j in range(1, m + 1):
        bt[0][j] = 2
    for i in range(1, n + 1):
        cur[0] = gap * i
        bt[i][0] = 1
        for j in range(1, m + 1):
            d = prev[j - 1] + sim(a[i - 1], b[j - 1])
            u = prev[j] + gap
            l = cur[j - 1] + gap
            if d >= u and d >= l:
                cur[j] = d
                bt[i][j] = 0
            elif u >= l:
                cur[j] = u
                bt[i][j] = 1
            else:
                cur[j] = l
                bt[i][j] = 2
        prev, cur = cur, prev
    pairs = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and bt[i][j] == 0:
            pairs.append((i - 1, j - 1))
            i -= 1
            j -= 1
        elif i > 0 and (j == 0 or bt[i][j] == 1):
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    if len(pairs) < min_frac * min(n, m):
        return []
    return pairs


def template_feat_sections(feat):
    """[(key, raw_section_bytes)] so non-filename keys survive verbatim."""
    out = []
    p = 0
    while p < len(feat):
        start = p
        klen = struct.unpack_from("<H", feat, p)[0]
        p += 2
        key = feat[p:p + klen].decode("latin-1")
        p += klen
        n = struct.unpack_from("<I", feat, p)[0]
        p += 4
        for _ in range(n):
            nlen = struct.unpack_from("<H", feat, p)[0]
            p += 2 + nlen + 4
        out.append((key, feat[start:p]))
    return out


def phone_dur_floors(ref_voice, pct):
    """phone name -> low percentile of that phone's dur_like in `ref_voice`.

    Read off a SHIPPED voice, so the floor is what a working inventory
    actually contains rather than a number someone picked.
    """
    import numpy as _np
    import vb_listen as _L
    d = _L.VOICES[ref_voice]
    vin = V.Riff(V.read_encoded(d / f"{ref_voice}.vin"))
    ver, udata = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(udata) // stride
    raw = _np.frombuffer(udata, dtype=_np.uint8,
                         count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    l2f = P.labl_to_feat(vin)
    pn = {v: k for k, v in phone_index(vin.get(b"feat")).items()}
    lut = _np.arange(256, dtype=_np.int64)
    for k, v in l2f.items():
        lut[k] = v
    ph = lut[raw[:, off["phone_center"]].astype(_np.int64)]
    dl = (raw[:, off["dur_like"]].astype(_np.int64)
          | (raw[:, off["dur_like"] + 1].astype(_np.int64) << 8))
    out = {}
    for p in _np.unique(ph):
        v = dl[(ph == p) & (dl > 0)]
        # Too few examples is no basis for a floor; leave that phone alone.
        if v.size >= 200:
            out[pn.get(int(p), "?")] = float(_np.percentile(v, pct))
    return out


def build_feat(template_feat, names):
    """Template's sections, with `filename` replaced by ours."""
    parts = []
    for key, raw in template_feat_sections(template_feat):
        if key != "filename":
            parts.append(raw)
            continue
        blk = [struct.pack("<H", 8) + b"filename" + struct.pack("<I", len(names))]
        for sid, nm in enumerate(names):
            nb = nm.encode("latin-1")
            blk.append(struct.pack("<H", len(nb)) + nb +
                       struct.pack("<I", sid))
        parts.append(b"".join(blk))
    return b"".join(parts)


# ⚠ The f0 bytes are NOT Hz. Ghidra (FUN_08e8ce60 / FUN_08e8b620) shows them
# compared against 0x15 (21) as an "absent" threshold and then used as
#     idx = clamp(cand_f0 - curve_offset - prev_f0, 0, curve_len-1)
#     cost = F0_EDGE_CHANGE_WEIGHT * curve[idx]
# i.e. a curve lookup on the DIFFERENCE between two units, never an absolute
# frequency. Raw Hz (our median 186) would put differences on ~5x the
# template's scale and saturate that clamp.
#
# So map onto the template's quantisation, fitted per-unit against F0 measured
# from Tom's own VDB (vb_f0_scale.py, f0_start: R^2 = 0.78, n = 3,659):
# Calibrated by matching the template's stored DISTRIBUTION, which is what a
# difference-into-a-curve actually requires. It lands at slope 0.216 against
# the independent per-unit regression's 0.2097 -- two unrelated methods
# agreeing, so the compressed scale is real and not a fitting artefact.
#
# ⚠ This is a DIFFERENT scale from the `mean` chunk's pitch column. Tom's
# stored f0_mid is 118 +/- 6.3 while his mean chunk says 123.8 +/- 22.1: the
# unit record holds the quantised value, the mean chunk holds real Hz. Do not
# compute one from the other.
F0_ABSENT_MAX = 21          # values <= this read as "no F0 here"


def fit_f0_quant(vin_riff, version, tracks):
    """Map our measured Hz onto the template's stored f0 distribution."""
    _v, data = V.unit_version(vin_riff)
    lay = V.UNIT_LAYOUT[version]
    stride, n = lay["size"], len(data) // lay["size"]
    raw = np.frombuffer(data, dtype=np.uint8,
                        count=n * stride).reshape(n, stride)
    t = raw[:, lay["f0"] + 2].astype(np.float64)
    t = t[t > 0]
    ours = np.concatenate(tracks) if tracks else np.array([120.0])
    ours = ours[ours > 0].astype(np.float64)
    if ours.size < 100 or t.size < 100:
        return lambda hz: max(F0_ABSENT_MAX + 1, min(255, int(round(hz))))
    t_med, t_sd = float(np.median(t)), float(t.std())
    o_med, o_sd = float(np.median(ours)), float(ours.std())
    slope = t_sd / o_sd if o_sd > 1e-6 else 1.0
    offset = t_med - slope * o_med
    print(f"  f0 quantisation: template median {t_med:.1f} sd {t_sd:.1f}; "
          f"ours {o_med:.1f} sd {o_sd:.1f}")
    print(f"    stored = {slope:.4f} * Hz + {offset:.2f}")

    def f(hz):
        return max(F0_ABSENT_MAX + 1,
                   min(255, int(round(slope * hz + offset))))
    return f


def f0_at(track, ms, quant):
    """Template-scaled F0 at a millisecond offset; 0 = unvoiced/off-end."""
    if track is None or ms < 0 or ms >= track.size:
        return 0
    hz = int(track[ms])
    return quant(hz) if hz > 0 else 0


def fit_f0_context(vin_riff, version):
    """f0_context = a*log(dur+1) + b, fitted on the TEMPLATE's own units.

    ⚠ Reports R². The relation is asserted by the existing pipeline and never
    shown to hold; if it is weak, a fitted value is no better than a constant
    and should be called out rather than shipped as if it were derived.
    """
    _v, data = V.unit_version(vin_riff)
    lay = V.UNIT_LAYOUT[version]
    stride, n = lay["size"], len(data) // lay["size"]
    raw = np.frombuffer(data, dtype=np.uint8, count=n * stride).reshape(n, stride)
    dl = raw[:, 0x0A].astype(np.int64) | (raw[:, 0x0B].astype(np.int64) << 8)
    fc = raw[:, lay["f0"] + 3].astype(np.float64)
    ok = (dl > 0) & (dl < 20000) & (fc > 0)
    x = np.log(dl[ok] + 1.0)
    y = fc[ok]
    A = np.column_stack([x, np.ones_like(x)])
    (a, b), *_ = np.linalg.lstsq(A, y, rcond=None)
    pred = a * x + b
    r2 = 1.0 - np.sum((y - pred) ** 2) / np.sum((y - y.mean()) ** 2)
    print(f"  f0_context fit: {a:.3f}*log(dur+1) + {b:.3f}   "
          f"R^2 = {r2:.4f}  (n={int(ok.sum()):,})")
    if r2 < 0.25:
        print("  ⚠ weak fit -- f0_context is largely NOT explained by "
              "duration; treat the written value as a placeholder")

    def f(dur):
        return int(np.clip(round(a * np.log(dur + 1.0) + b), 0, 255))
    return f


def phone_index(template_feat):
    """phone name -> phone_center, from the template's feat['name'] pairs."""
    for key, raw in template_feat_sections(template_feat):
        if key != "name":
            continue
        p = 2 + len(key)
        n = struct.unpack_from("<I", raw, p)[0]
        p += 4
        names = []
        for _ in range(n):
            nlen = struct.unpack_from("<H", raw, p)[0]
            p += 2
            names.append(raw[p:p + nlen].decode("latin-1"))
            p += nlen + 4
        # 92 entries are 46 phones x {1,2}; the phone_center is the pair index.
        idx = {}
        for i, nm in enumerate(names):
            base = nm[:-1]
            if nm.endswith("1"):
                idx[base] = i // 2
        return idx
    return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav-dir", required=True)
    ap.add_argument("--tg-dir", required=True)
    ap.add_argument("--f0", dest="f0_mode", default="absent",
                    choices=("absent", "calibrated"),
                    help="what to write into f0_start/end/mid. 'absent' leaves "
                         "them below the engine's 0x15 threshold so the f0 "
                         "cost is skipped -- measured far better here (18.9% "
                         "vs 40.3% ASR word error) because f0tr is still "
                         "Tom's. Use 'calibrated' only with a regenerated f0tr.")
    ap.add_argument("--trim-silence", action="store_true",
                    help="shrink non-pau phone spans to their voiced extent. "
                         "Removes the gap a mostly-silent unit emits WITHOUT "
                         "losing the unit -- dropping them cost 40pp of ASR "
                         "word error on a corpus this thin.")
    ap.add_argument("--seg-dir", default=None,
                    help="vb_segcap output. When a stem has a .seg it is used "
                         "INSTEAD of the TextGrid: exact engine boundaries in "
                         "the voice's own phone space, no ARPAbet, no NW.")
    ap.add_argument("--drop-words", default=None,
                    help="file of WORDS whose units to withhold outright, for "
                         "mispronunciations no dictionary check can see "
                         "(e.g. 'alki', said AL-kye but spelled as if /-ki/)")
    ap.add_argument("--drop-l2s", default=None,
                    help="path to a reference dictionary (english_us_arpa."
                         "dict). Units cut from words ABSENT from it are "
                         "withheld: the FE invented those pronunciations and "
                         "MFA aligned the invention onto the audio.")
    ap.add_argument("--level-target", type=float, default=None,
                    help="normalise every recording's SPEECH level to this "
                         "dBFS before the u-law encode. jill sits at -13.4 "
                         "and tom at -11.4; ours is -16.9. Off by default.")
    ap.add_argument("--level-max-gain", type=float, default=4.0,
                    help="never scale a recording by more than this factor "
                         "(4.0 = +12 dB), so one badly-modulated capture "
                         "cannot be amplified into its own noise floor")
    ap.add_argument("--dur-ceil-pct", type=float, default=100.0,
                    help="withhold units LONGER than this percentile of the "
                         "reference voice's own duration for that phone. 100 "
                         "= no ceiling. 99 catches the 320 ms /ae/ that made "
                         "\"management\" sound like \"mahonagement\".")
    ap.add_argument("--rvc-phones", default=None,
                    help="comma list of phones converted units may serve, e.g. "
                         "zh,uh,en,jh. Converted units for any OTHER phone are "
                         "withheld from preselection. Both previously measured "
                         "configurations admitted converted units for every "
                         "phone and both were worse than admitting none.")
    ap.add_argument("--rvc-policy", default="prefer-real",
                    choices=("prefer-real", "equal"),
                    help="what to do with rvc_* recordings. 'prefer-real' "
                         "drops converted units from any context group her own "
                         "audio already covers; 'equal' lets them compete. "
                         "Measured: equal 19.0%% ASR word error, prefer-real "
                         "22.2%%, neither present 14.3%% -- but none of that "
                         "has been judged by ear.")
    ap.add_argument("--rvc-equal-phones", default=None,
                    help="comma list of phones for which 'prefer-real' does "
                         "NOT strip converted units. Her own audio wins "
                         "everywhere else. For phones she barely has, "
                         "prefer-real leaves the DP one token to splice into "
                         "every context, which is what 'disjointed' sounds "
                         "like: donnafin2's REACHABLE y/el/b/aa/hh sit at "
                         "0.29-0.49 of jill per 100k while the converted units "
                         "for them are in the table and unreachable.")
    ap.add_argument("--voice", default="jillrt")
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--select", default=None,
                    help="JSON from vb_select.py listing the recordings to use")
    ap.add_argument("--dur-floor", default=None,
                    help="withhold units shorter than their own phone's low "
                         "percentile in this REFERENCE voice (e.g. jill) from "
                         "preselection. Units are kept in the table; only "
                         "their candidacy is removed.")
    ap.add_argument("--dur-floor-pct", type=float, default=2.0)
    ap.add_argument("--drop", default=None,
                    help="JSON with an `exclude` list of STEMS to leave out. "
                         "For recordings whose transcript describes different "
                         "audio than the aligner put it on (vb_extentcheck); "
                         "their units carry labels for sound they do not hold.")
    a = ap.parse_args()

    if a.voice in ("mara", "craig", "donna", "tom", "jill"):
        print("refusing: build into a NEW name, never a vendor voice",
              file=sys.stderr)
        return 1

    tdir = REPO / "en-US" / TEMPLATE
    tvin = V.Riff(V.read_encoded(tdir / f"{TEMPLATE}.vin"))
    tvdb = V.Riff(V.read_encoded(tdir / f"{TEMPLATE}8.vdb"))
    tfeat = tvin.get(b"feat")
    pidx = phone_index(tfeat)
    # `phone_center` is stored in LABL space (the ccos label order) and the
    # engine maps it through labl_to_feat. Storing a feat id instead would
    # mislabel exactly the phones where the two orders differ -- for Tom the
    # dx/d/dh 3-cycle and the er/en swap, i.e. five very common phones.
    l2f = P.labl_to_feat(tvin)
    f2l = {f: l for l, f in l2f.items()}
    f0ctx = fit_f0_context(tvin, UNIT_VERSION)
    import numpy as _np
    # ⚠ SAMPLE THE F0 TRACKS WHETHER OR NOT --select WAS GIVEN. Gating this on
    # --select meant a build without one fed `fit_f0_quant` nothing, so it fell
    # back to the IDENTITY map and wrote raw Hz into a field whose template
    # scale is median 118 +/- 6.3. Tom's f0tr and the difference-curve then
    # index far out of range and clamp, and selection degrades badly -- ASR
    # word error 18.9% -> 56.4% with every other field byte-identical and every
    # summary check unchanged. Worse, before the tracks existed at all the
    # field came out at ~0, below the engine's 0x15 "absent" threshold, so the
    # f0 cost silently did nothing and the voice looked FINE. Both failure
    # modes are invisible from the build log.
    _sel_ids = (json.loads(Path(a.select).read_text(encoding="utf-8"))["ids"]
                if a.select else
                sorted(p.stem for p in Path(a.wav_dir).glob("*.f0")))
    _samp = [_np.frombuffer((Path(a.wav_dir) / (s + ".f0")).read_bytes(),
                            dtype=_np.uint8)
             for s in _sel_ids[:400]
             if (Path(a.wav_dir) / (s + ".f0")).is_file()]
    if not _samp:
        print("  ⚠ NO .f0 TRACKS FOUND -- f0 fields will be uncalibrated. "
              "Run vb_f0.py over the audio dir first.", file=sys.stderr)
    f0quant = fit_f0_quant(tvin, UNIT_VERSION, _samp)
    pau_feat = pidx.get("pau", 32)
    print(f"template {TEMPLATE}: {len(pidx)} phones in feat['name'], "
          f"{len(f2l)} labl slots, pau feat id {pau_feat}")

    wdir, gdir = Path(a.wav_dir), Path(a.tg_dir)
    sdir = Path(a.seg_dir) if a.seg_dir else None
    trim_silence = a.trim_silence
    f0_mode = a.f0_mode
    if sdir is not None and not sdir.is_dir():
        print(f"no such --seg-dir: {sdir}", file=sys.stderr)
        return 1
    # ⚠ A .seg IS AS GOOD AS A TEXTGRID -- better, in fact. Requiring a
    # TextGrid silently skipped every RVC-ingested recording, which has engine
    # segmentation and no aligner output at all: the build would have reported
    # a normal unit count and simply not contained them.
    stems = sorted(p.stem for p in wdir.glob("*.wav")
                   if (gdir / f"{p.stem}.TextGrid").is_file()
                   or (sdir is not None and (sdir / f"{p.stem}.seg").is_file()))
    if a.select:
        keep = set(json.loads(Path(a.select).read_text(encoding="utf-8"))["ids"])
        stems = [s for s in stems if s in keep]
        print(f"selection: {len(stems):,} of {len(keep):,} listed recordings")
    if a.drop:
        ex = set(json.loads(Path(a.drop).read_text(encoding="utf-8"))
                 .get("exclude", []))
        have = set(stems)
        # ⚠ NAME THE ONES THAT WERE NOT THERE. A drop list that matches nothing
        # -- a renamed stem, a stale path -- builds the UNFILTERED voice and
        # reports success, and the comparison then measures two identical
        # inventories and calls the difference noise.
        absent = sorted(ex - have)
        stems = [s for s in stems if s not in ex]
        print(f"drop list: {len(ex) - len(absent)} of {len(ex)} removed "
              f"({len(have):,} -> {len(stems):,} recordings)")
        for s in absent:
            print(f"  ⚠ not in the corpus, so not dropped: {s}")
    if a.limit:
        stems = stems[:a.limit]
    # ⚠ file_idx is a u16. Exceeding this wraps SILENTLY: a build from 91,774
    # renders produced exactly 65,536 distinct file_idx values and ~26,000
    # recordings' units addressed the wrong audio. Refuse rather than corrupt.
    if len(stems) > 65535:
        print(f"refusing: {len(stems):,} recordings exceeds the u16 file_idx "
              f"limit of 65,535. Run vb_select.py and pass --select.",
              file=sys.stderr)
        return 1
    print(f"{len(stems):,} wav+TextGrid pairs")

    data = bytearray()
    indx = []
    units = []
    n_skip_align = n_skip_phone = n_skip_long = n_skip_silent = 0
    n_seg_rec = n_seg_bad = 0
    n_fe_mismatch = 0
    fe_mismatch_stems = []
    n_chunk_extra = n_lp_over = n_gap_split = 0
    # Cross-check: the engine's captured ctx and the key we derive from
    # slot_ctx.c's formula come from completely different code paths, so
    # disagreement means one of them is wrong.
    n_ctx_seen = n_ctx_bad = 0
    n_sp = 0
    n_no_syl = 0
    n_clip = n_samp = n_lvl = 0
    lvl_gain = []
    word_recs, syl_recs = [], []

    for sid, stem in enumerate(stems):
        with wave.open(str(wdir / f"{stem}.wav")) as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2:
                continue
            sr = w.getframerate()
            pcm = w.readframes(w.getnframes())
        # ⭐ LEVEL NORMALISATION, BEFORE THE u-LAW ENCODE so there is no double
        # quantisation. Each recording's SPEECH level is measured on frames
        # within 25 dB of its own loud frames -- so leading silence and a
        # quietly-modulated office are handled the same way -- and scaled to
        # one global target.
        #
        # ⚠ THIS WAS MEASURED TO HAVE NO HEADROOM AND IS ENABLED ANYWAY, on
        # purpose. Per-recording spread is 8.5 dB against jill's 8.5, so this
        # is NOT closing a quality gap with the vendor. What it buys is
        # predictability: her median sits at -16.9 dBFS against jill's -13.4
        # and tom's -11.4, so the whole voice is quiet, and every arm built
        # from this corpus inherits that. Requested explicitly.
        #
        # ⚠ CLIPPING IS COUNTED AND REPORTED. Scaling up a recording that
        # already peaks near full scale is how a level pass silently makes
        # things worse, and a build log that does not mention it cannot be
        # trusted to have checked.
        if a.level_target is not None:
            _p = _np.frombuffer(pcm, dtype="<i2").astype(_np.float64)
            if _p.size >= 320:
                nf = _p.size // 160
                fr = _p[:nf * 160].reshape(nf, 160)
                db = 20.0 * _np.log10(
                    _np.sqrt((fr * fr).mean(axis=1) + 1e-9) / 32768.0 + 1e-12)
                hi = _np.percentile(db, 95)
                sp = db[db > hi - 25.0]
                if sp.size >= 4:
                    cur = float(_np.median(sp))
                    g = 10.0 ** ((a.level_target - cur) / 20.0)
                    g = min(g, a.level_max_gain)
                    scaled = _p * g
                    n_clip += int((_np.abs(scaled) > 32767.0).sum())
                    n_samp += scaled.size
                    n_lvl += 1
                    lvl_gain.append(20.0 * _np.log10(max(g, 1e-9)))
                    pcm = _np.clip(scaled, -32768.0,
                                   32767.0).astype("<i2").tobytes()
        ulaw = audioop.lin2ulaw(pcm, 2)
        # Per-recording speech level and envelope, for the silent-unit filter
        # below. Relative to THIS recording, so a quietly-recorded office is
        # not mistaken for silence.
        _pcm = _np.frombuffer(pcm, dtype="<i2").astype(_np.float64)
        if _pcm.size >= 800:
            _w = 40
            _env = _np.sqrt(_np.convolve(_pcm * _pcm,
                                         _np.ones(_w) / _w, mode="same"))
            _p95 = float(_np.percentile(_env, 95))
        else:
            _env, _p95 = None, 0.0
        # ⚠ file_idx must be the INDX POSITION, not the enumerate index. The
        # format check above can `continue` before this append, and a single
        # rejected wav would then shift every later unit onto a different
        # recording's audio.
        sid0 = len(indx)
        rec_off = len(data)
        bpms = max(1, sr // 1000)     # µ-law: one byte per sample
        indx.append((rec_off, stem))
        data.extend(ulaw)

        seg = seg_ph = None
        if sdir is not None:
            sp = sdir / f"{stem}.seg"
            if sp.is_file():
                seg, seg_ph, nbad = read_seg(sp)
                n_seg_bad += nbad
                if not seg:
                    seg = seg_ph = None

        fe_path = wdir / f"{stem}.fe"
        # ⚠ KEEP pau. It is hp_class 64/65 and a voice with no silence units
        # cannot render a pause -- the first build had zero units in those
        # classes and every render came out with "0 interword pauses".
        fe = [p for p in vb_fe.parse_block(
            fe_path.read_text(encoding="utf-8", errors="replace"),
            keep_pau=True)
            if p is not vb_fe.BREAK] if fe_path.is_file() else []
        # ⛔⛔ THE `.seg` PATH HAD NO CROSS-CHECK, AND THAT COST A CORPUS.
        # Units come from the engine's own segmentation of the render
        # (`.seg`), word/syllable anchors come from the FE tagging (`.fe`).
        # Nothing tied the two together, so when a `.fe` was written from a
        # DIFFERENT phrase than the audio, the anchors named that other
        # sentence's words and every index still resolved -- no error, no
        # warning. donnaf0u shipped with the `tornado` anchor pointing at
        # "...the shift...", 92 of 792 recordings wrong wholesale, ALL of them
        # on this path: her MFA recordings were immune only because
        # `align(fe, mfa)` below fails and skips them.
        #
        # Measured cause: 2,218 `rvc_texts/*.txt` against 2,522 `audio/*.fe`,
        # i.e. the FE pass ran over a different and larger phrase list and the
        # outputs were named by index against a mismatched ordering.
        #
        # The guard is the one the other path already had, made explicit: the
        # two phone streams must describe the same utterance. They will not be
        # identical -- the FE emits phrase-boundary pau the segmentation may
        # not -- so compare as sequences and require most of it to line up.
        fe_ok = True
        if seg is not None and fe and seg_ph:
            fe_ids = [pidx.get(p) for p in fe]
            fe_ids = [x for x in fe_ids if x is not None]
            import difflib as _dl
            ratio = _dl.SequenceMatcher(None, fe_ids, list(seg_ph)).ratio()
            if ratio < FE_SEG_MIN_RATIO:
                n_fe_mismatch += 1
                if len(fe_mismatch_stems) < 12:
                    fe_mismatch_stems.append((stem, round(ratio, 3)))
                # The AUDIO and its phone labels are still good inventory --
                # only the word tokens are somebody else's. Keep the units,
                # refuse the anchors.
                fe_ok = False

        pairs = []
        if seg is None:
            # SILENCE contains "", so MFA's untitled gaps become pau too.
            mfa = [(s, e, "pau" if lab.strip().lower() in SILENCE else lab)
                   for s, e, lab in phone_tier(gdir / f"{stem}.TextGrid")]
            pairs = align(fe, mfa)
            if not pairs:
                n_skip_align += 1
                continue

        # The engine's own per-slot sp/ctx targets, captured by vb_spcap.py.
        # `sp` are column indices into the five proscost matrices and are
        # 1-BASED on every shipped voice, so leaving them 0 puts the prosody
        # cost out of range and it contributes nothing to selection.
        # F0 track, one byte per millisecond, from vb_f0.py.
        f0_path = wdir / f"{stem}.f0"
        f0trk = (np.frombuffer(f0_path.read_bytes(), dtype=np.uint8)
                 if f0_path.is_file() else None)

        sp_path = wdir / f"{stem}.sp"
        slots = []
        if sp_path.is_file():
            try:
                slots = json.loads(sp_path.read_text(encoding="utf-8"))
            except ValueError:
                slots = []

        # The FE phone sequence, in the order the engine spoke it, is what
        # every context below is derived from -- see slot_ctx.c:110-124.
        # ⚠ Carry the FE index: a phone dropped by the alignment would
        # otherwise shift every later unit against the engine's slot list.
        seq = []
        if seg is not None:
            # ⭐ ENGINE-DERIVED. The half boundary is where the engine split,
            # and the phone is the one it placed -- both exact, so none of the
            # rejection below can trigger and no context can shift.
            for k, ent in enumerate(seg):
                if ent is not None and ent[3] > ent[1]:
                    seq.append((ent[0], ent[1], ent[2], ent[3], k))
            n_seg_rec += 1
        else:
          for fi, mi in pairs:
            f = pidx.get(fe[fi])
            if f is None:
                n_skip_phone += 1
                continue
            s, e, _lab = mfa[mi]
            lo, hi = int(round(s * 1000)), int(round(e * 1000))
            # ⚠ REJECT IMPLAUSIBLE SPANS. A half-phone is ~35 ms; jill's
            # longest non-pau unit is a few hundred ms and her DP never
            # selects one over 250 ms. Where the FE<->MFA alignment pairs one
            # phone against a huge MFA segment, the resulting "half-phone"
            # holds whole words. Those units are not merely bad, they are
            # PREFERENTIALLY CHOSEN -- 0.14% of the inventory supplied 1.83%
            # of selections -- and the engine then compresses a second of
            # speech into a 40 ms slot, which is what destroyed the audio.
            half = (hi - lo) // 2
            if half > (MAX_PAU_HALF_MS if f == pau_feat else MAX_HALF_MS):
                n_skip_long += 1
                continue
            # ⚠ TRIM the silence off a non-pau span, do NOT drop the unit.
            # Donna's CRS recordings hold far more inter-word silence than
            # Jill's and the alignment hands a share of it to the neighbouring
            # phone: 17.2% of her non-pau units are over 75% silent against
            # Jill's 8.5%, and selecting one for a consonant emits a hole.
            # DROPPING them was measured and was much worse -- 20,995 units
            # (6.1%) removed took ASR word error from 18.9% to 59.2%, because
            # her inventory is far too thin to lose coverage. Trimming removes
            # the hole and keeps the unit.
            # ⚠ Trim at the PHONE, before the halves are cut, so the two halves
            # stay adjacent and the mid split stays inside real audio.
            if (f != pau_feat and _env is not None and _p95 > 0
                    and trim_silence):
                sps = sr // 1000
                # `win` -- NOT `seg`, which already holds this recording's
                # engine segmentation; shadowing it made fe_feat None.
                win = _env[lo * sps:hi * sps]
                if win.size:
                    voiced = _np.flatnonzero(win >= 0.05 * _p95)
                    if voiced.size:
                        a0 = lo + int(voiced[0]) // sps
                        a1 = lo + int(voiced[-1]) // sps + 1
                        # Keep a small margin so a stop's own closure and the
                        # onset transient survive.
                        a0 = max(lo, a0 - 8)
                        a1 = min(hi, a1 + 8)
                        if a1 - a0 >= 12 and (a0 > lo or a1 < hi):
                            n_skip_silent += 1
                            lo, hi = a0, a1
            if hi > lo:
                seq.append((f, lo, (lo + hi) // 2, hi, fi))

        # ⭐ CHUNK THE RECORDING so no unit is more than CHUNK_MS into its own
        # indx entry. `bounds` holds each chunk's start in ms; chunk 0 is the
        # recording's own entry, the rest get appended entries pointing into
        # the same contiguous audio.
        # ⚠ `hi_max` guards the unit-edge requirement: a boundary is only
        # placed where NO earlier unit's audio reaches past it. The .seg path
        # tiles exactly so the first candidate always takes it; the MFA path
        # can hand two phones overlapping spans, and cutting inside one would
        # truncate it against the clamp in decode_unit_samples.
        bounds, hi_max, prev_hi = [0], 0, None
        for (_f, lo, _mid, hi, _fi) in seq:
            # Two independent reasons to start a new entry: the local_pos
            # ceiling, and a hole the engine would otherwise read straight
            # through.
            over = hi - bounds[-1] > CHUNK_MS
            hole = prev_hi is not None and lo - prev_hi > GAP_SPLIT_MS
            if ((over or hole) and lo > bounds[-1]
                    and lo >= hi_max and lo * bpms < len(ulaw)):
                bounds.append(lo)
                if hole and not over:
                    n_gap_split += 1
            if hi > hi_max:
                hi_max = hi
            prev_hi = hi
        chunk_of, ci = [], 0
        for (_f, lo, _mid, _hi, _fi) in seq:
            while ci + 1 < len(bounds) and lo >= bounds[ci + 1]:
                ci += 1
            chunk_of.append(ci)
        for k, c in enumerate(bounds[1:], 1):
            indx.append((rec_off + c * bpms, f"{stem}{CHUNK_SEP}{k}"))
        n_chunk_extra += len(bounds) - 1

        # ⚠ Context comes from the FULL FE segment list, not from the aligned
        # subset. slot_ctx.c indexes `fe_segments_in_order[pos + i - 2]`, so
        # if the alignment drops even one phone, deriving neighbours from the
        # surviving units silently shifts every context after it.
        # With a .seg the engine's own stream IS the full list, and it is
        # already one entry per phone, so it serves directly.
        fe_feat = (seg_ph if seg is not None
                   else [pidx.get(p) for p in fe])

        def feat_at(k):
            if 0 <= k < len(fe_feat) and fe_feat[k] is not None:
                return fe_feat[k]
            return pau_feat

        # ckls/cklx anchors: whole words and syllables, as GLOBAL unit spans.
        # span_start is the L unit of the token's first phone, span_end the R
        # unit of its last -- an invariant Tom satisfies exhaustively.
        fe_to_seq = {fe_i: k for k, (_f, _lo, _mid, _hi, fe_i) in enumerate(seq)}
        base = len(units)
        try:
            w_spans, s_spans = vb_fe.parse_spans(
                fe_path.read_text(encoding="utf-8", errors="replace")) \
                if fe_ok else ([], [])
        except (OSError, ValueError):
            w_spans, s_spans = [], []
        for dest, spans in ((word_recs, w_spans), (syl_recs, s_spans)):
            for text, a_i, b_i in spans:
                ka, kb = fe_to_seq.get(a_i), fe_to_seq.get(b_i)
                if ka is None or kb is None or kb < ka:
                    continue
                dest.append((text, base + 2 * ka, base + 2 * kb + 1, stem))

        # ⭐ +0x15 MARKS A SYLLABLE START, NOT THE FIRST HALF OF A PHONE.
        #
        # The field was written as `1 if side == 0` -- 50.00% of units, every
        # gap exactly 2 half-phones. The shipped voices are 19.65% (tom) and
        # 19.93% (jill), median gap 4 and mean 4.8, i.e. one flag every ~2.4
        # phones. That is a syllable, and a half-phone inventory can never be
        # 20% "first halves".
        #
        # It is not a cosmetic label. `FUN_08e89530`, reached unconditionally
        # from `SWIttsUSelUnitSelection`, gates the syllable-index advance on
        # this byte and then indexes the DURATION tree with the result:
        #
        #   if (u != first && *(char *)(rec + 0x15) != 0 && tgt < last)
        #       walk tgt forward to the next differing syllable index;
        #   durt_leaf = lookup(phone_center, syl_idx[tgt]);
        #
        # Firing it every phone runs that pointer 2.4x too fast, so most units
        # of a span are scored against the wrong syllable's duration target.
        # Our own engine implements the same gate (usel/anchor_score.c), so
        # this was corrupting our renders too, not only real Speechify's.
        syl_start_pos = set()
        for _text, a_i, _b_i in s_spans:
            k = fe_to_seq.get(a_i)
            if k is not None:
                syl_start_pos.add(k)
        if seq and not syl_start_pos:
            n_no_syl += 1

        for pos, (f, lo, mid, hi, fe_i) in enumerate(seq):
            u_chunk = chunk_of[pos]
            u_sid = sid0 + u_chunk
            u_base = bounds[u_chunk]
            # A chunk start is a recording start as far as the engine is
            # concerned: different file_idx, so the uid+1 run breaks there.
            u_head = pos == 0 or chunk_of[pos - 1] != u_chunk
            for side, (b0, b1) in enumerate(((lo, mid), (mid, hi))):
                d = max(1, b1 - b0)
                sl = slots[fe_i * 2 + side] if fe_i * 2 + side < len(slots) \
                    else None
                sp = sl["sp"] if sl else [0, 0, 0, 0, 0]
                if sl:
                    n_sp += 1
                # ⚠ ALL FIVE context slots take the CENTRE's side. There is no
                # side flip for the neighbours; slot_ctx.c fills
                # ctx5[i] = phone[pos+i-2]*2 + side, and out-of-range becomes
                # pau*2 + side. The prsl key is slots 1,2,3 of that.
                key = ((feat_at(fe_i - 1) * 2 + side) * 10000
                       + (f * 2 + side) * 100
                       + (feat_at(fe_i + 1) * 2 + side))
                ctx = bytes(f2l.get(feat_at(fe_i + o), 255)
                            for o in (-2, -1, 1, 2))
                if sl:
                    c = sl["ctx"]
                    n_ctx_seen += 1
                    if len(c) >= 4 and (c[1] * 10000 + c[2] * 100
                                        + c[3]) != key:
                        n_ctx_bad += 1
                # ⚠ NO CLAMP. This used to be `min(b0, 0xFFFF)`, which is a
                # silent truncation `pack_unit` would not have caught either
                # (it masks with & 0xFFFF). The chunking above keeps every
                # offset in range; if it ever does not, that is a build fault
                # and must stop the build, not become 21% aliased units.
                lp = b0 - u_base
                if lp > 0xFFFF:
                    n_lp_over += 1
                    lp = 0xFFFF
                units.append({
                    "uid": 0, "file_idx": u_sid, "local_pos": lp,
                    "u08": 0, "dur_like": min(d, 0xFFFF),
                    # sp[0..4] = sylInPhrase, sylType, wordInPhrase,
                    # sylInWord, phoneInSyl -- the record's field order.
                    "sp_syl_in_phrase": sp[0] & 0xFF,
                    "sp_syl_type": sp[1] & 0xFF,
                    "sp_word_in_phrase": sp[2] & 0xFF,
                    "sp_syl_in_word": sp[3] & 0xFF,
                    # ⚠ ABSENT BY DEFAULT, AND THAT IS A MEASURED CHOICE.
                    # `FUN_08e8ce60` reads anything <= 0x15 as "no F0 here" and
                    # skips the f0 cost, and on this voice that is much the
                    # best configuration -- ASR word error, same inventory,
                    # only these three fields differing:
                    #     absent      18.9%
                    #     calibrated  40.3%
                    #     raw Hz      56.4%
                    # The reason is that `f0tr` is still TOM's: any real f0 we
                    # store is scored against HIS contour, so it drags
                    # selection toward his prosody instead of hers. The shipped
                    # voices point the same way -- jill's own f0 fields carry
                    # almost no information about her F0 (R^2 = 0.0014), so
                    # they are not using this cost either.
                    # Switch to --f0 calibrated only WITH a regenerated f0tr.
                    "f0_start": (f0_at(f0trk, b0, f0quant)
                                 if f0_mode == "calibrated" else 0),
                    "f0_end": (f0_at(f0trk, b1, f0quant)
                               if f0_mode == "calibrated" else 0),
                    "f0_mid": (f0_at(f0trk, (b0 + b1) // 2, f0quant)
                               if f0_mode == "calibrated" else 0),
                    "f0_context": f0ctx(d),
                    # LABL space, not feat -- the engine maps it back.
                    "phone_center": f2l.get(f, f),
                    "is_first_half": (1 if (side == 0
                                            and pos in syl_start_pos) else 0),
                    "voice_const": 3, "phone_ctx": ctx,
                    # ⚠ flag_b gates the ZERO-COST join: the engine takes
                    # `curr_uid == prev_uid + 1 && curr.flag_b` as a free
                    # same-recording continuation. The first unit of a
                    # recording follows the LAST unit of the previous one, so
                    # leaving it set makes every recording boundary a free
                    # join between unrelated audio. Tom clears it on 18,186
                    # units (boundaries are a subset of those).
                    # A CHUNK head counts too. The audio either side of a
                    # chunk boundary really is contiguous, but the emitter
                    # breaks the run there anyway (`rn.file_idx != rp.file_idx`
                    # in spfy_synth.c), so leaving flag_b set would have the DP
                    # price a free join the concatenator then performs for
                    # real.
                    "flag_b": 0 if (side == 0 and u_head) else 1,
                    "context_cost": 0,
                    "_key": key, "_ph": f,
                })

    # The indx ends with a sentinel whose offset is the total data size, so a
    # recording's length is always next_offset - offset.
    indx.append((len(data), ""))
    if n_lvl:
        _g = _np.array(lvl_gain)
        print(f"  level: {n_lvl:,} recordings scaled to "
              f"{a.level_target:.1f} dBFS, gain median {_np.median(_g):+.1f} "
              f"dB (p5 {_np.percentile(_g, 5):+.1f}, "
              f"p95 {_np.percentile(_g, 95):+.1f}); "
              f"clipped {n_clip:,}/{n_samp:,} samples "
              f"({100.0 * n_clip / max(n_samp, 1):.4f}%)")
    print(f"  {len(indx)-1:,} indx entries ({len(indx)-1-n_chunk_extra:,} "
          f"recordings + {n_chunk_extra:,} splits, of which "
          f"{n_gap_split:,} at gaps > {GAP_SPLIT_MS} ms), "
          f"{len(data):,} bytes of u-law")
    if n_fe_mismatch:
        print(f"⛔ {n_fe_mismatch:,} recording(s) had a `.fe` that does NOT "
              f"describe the same utterance as their `.seg`\n   (ratio < "
              f"{FE_SEG_MIN_RATIO}). Their units are kept; their word and "
              f"syllable ANCHORS are refused,\n   because an anchor bypasses "
              f"preselection and would make the voice say another word.")
        for st, r in fe_mismatch_stems:
            print(f"     {st:<28s} {r}")
        print(f"   ⚠ Fix the SOURCE: regenerate each `.fe` from the `.txt` "
              f"that was actually\n     rendered, then rebuild -- these "
              f"recordings are otherwise good material.")
    if n_lp_over:
        print(f"refusing: {n_lp_over:,} units still exceed the u16 local_pos "
              f"limit after chunking at {CHUNK_MS:,} ms. Lower CHUNK_MS or "
              f"find why no unit edge was available.", file=sys.stderr)
        return 1
    # The pre-loop guard counted recordings; chunking adds entries, and
    # file_idx is the same u16 either way.
    if len(indx) - 1 > 65535:
        print(f"refusing: {len(indx)-1:,} indx entries after chunking exceeds "
              f"the u16 file_idx limit of 65,535.", file=sys.stderr)
        return 1
    # Names are the engine's key into the VDB (feat.filename -> indx binary
    # search), so a duplicate would silently point two entries at one offset.
    _nm = [nm for _o, nm in indx[:-1]]
    if len(set(_nm)) != len(_nm):
        print(f"refusing: {len(_nm)-len(set(_nm)):,} duplicate recording "
              f"names in indx.", file=sys.stderr)
        return 1
    print(f"  {len(units):,} half-phone units"
          f"   (skipped {n_skip_align} unalignable, "
          f"{n_skip_phone} unknown-phone, {n_skip_long} over-long; "
          f"{n_skip_silent} spans trimmed of silence)")
    if sdir is not None:
        print(f"  ⭐ {n_seg_rec:,}/{len(stems):,} recordings used the ENGINE's "
              f"own segmentation; {n_seg_bad:,} phones dropped on a "
              f"half-pair mismatch")
    print(f"  sp targets from the engine: {n_sp:,}/{len(units):,} units "
          f"({100.0*n_sp/max(len(units),1):.1f}%)")
    # ⚠ COMPARE THIS TO THE SHIPPED VOICES, NOT TO A THRESHOLD. tom 19.65%,
    # jill 19.93%. 50% means the field reverted to marking phone starts; 0%
    # means the FE gave us no syllable spans and the engine's D-target will
    # never advance.
    _fh = sum(1 for u in units if u["is_first_half"])
    print(f"  syllable starts (unit +0x15): {_fh:,} "
          f"({100.0*_fh/max(len(units),1):.2f}%)   [tom 19.65, jill 19.93]")
    if n_no_syl:
        print(f"  ⚠ {n_no_syl:,} recordings had NO syllable spans from the FE; "
              f"their units can never advance the engine's duration target",
              file=sys.stderr)
    if n_ctx_seen:
        print(f"  ctx cross-check: {n_ctx_seen-n_ctx_bad:,}/{n_ctx_seen:,} "
              f"agree with our prsl key ({100.0*(n_ctx_seen-n_ctx_bad)/n_ctx_seen:.2f}%)")
    if not units:
        print("nothing built", file=sys.stderr)
        return 1

    for i, u in enumerate(units):
        u["uid"] = i

    # ---- VDB ----
    ib = [struct.pack("<I", len(indx))]
    for off, nm in indx:
        nb = nm.encode("latin-1")
        ib.append(struct.pack("<I", off) + struct.pack("<H", len(nb)) + nb)
    vdb_chunks = []
    for tag, body, pad in tvdb.chunks:
        if tag == b"indx":
            vdb_chunks.append((tag, b"".join(ib), pad))
        elif tag == b"data":
            vdb_chunks.append((tag, bytes(data), pad))
        else:
            vdb_chunks.append((tag, body, pad))
    vdb_out = V.Riff(V.read_encoded(tdir / f"{TEMPLATE}8.vdb"))
    vdb_out.chunks = vdb_chunks
    vdb_bytes = vdb_out.to_bytes()
    vdb_out.declared = len(vdb_bytes) - 8
    vdb_bytes = vdb_out.to_bytes()

    # ---- prsl, keyed exactly as the FE will query ----

    buckets = defaultdict(list)
    for u in units:
        buckets[u["_key"]].append(u["uid"])
    # ⭐ THE WIDE GROUPS ARE NOT OPTIONAL. Bucketing by exact key alone gives a
    # voice with no graceful degradation: the real 3.0.5 walks
    # exact -> one-sided -> (92, c, 92) and, finding none of them, raises 7059
    # "no valid units found at index" and returns NO AUDIO. donnart shipped
    # 11,612 groups, every one exact, against tom's 76,676 with 3,594 wide.
    # See vb_prsl.with_fallbacks -- the rule is derived from tom and jill, and
    # regenerating THEIR wide groups from THEIR exact ones reproduces all
    # 3,594 keys and every candidate set.
    # ⭐ REAL AUDIO WINS. RVC-derived recordings are ingested to cover contexts
    # her own recordings cannot reach -- not to compete with them. Ingested as
    # equals they took over: join miss fell 5.28% -> 2.66% because the DP found
    # so many more whitelisted pairs among them, and ASR word error rose
    # 14.3% -> 19.0% at n=60 because they displaced real units that were fine.
    #
    # So a context group keeps its REAL units if it has any, and falls back to
    # converted ones only where she has nothing. Coverage is gained without
    # anything being replaced.
    # ⭐⭐ EVERY UNIT THIS BUILD DECIDES IS UNFIT GOES IN HERE, because
    # preselection is NOT the only path into the output.
    #
    # `spfy_synth.c:5104` expands multi-UID WORD and SYLLABLE anchor candidates
    # across their whole half-phone span, OVERWRITING the per-half-phone picks
    # the DP made from the prsl pools. Those anchors come from `ckls`/`cklx`,
    # not from prsl, so a unit withheld from every preselection group can still
    # be played -- which is exactly what happened: the /ae/ that makes
    # "management" sound like "mahonagement" is in NO prsl group of donnadg and
    # the engine emits it anyway, while that slot's own pool held one entirely
    # different unit.
    # ⭐ UNITS CUT FROM A WORD THE FE HAD TO INVENT A PRONUNCIATION FOR.
    #
    # MFA was handed a dictionary built from the FE, so every word HAS an
    # entry -- the entry is just a letter-to-sound guess for anything the FE
    # did not know, and MFA then force-aligns those invented phones onto the
    # audio. "mahoning" gave "management" a 320 ms /ae/; "monterio" gave
    # "interior" its "-terrier".
    #
    # The proxy for "the FE guessed" is absence from the 208k-entry stock
    # `english_us_arpa.dict`: 96 words, 4,994 phone tokens, 3.0% of the corpus.
    #
    # ⚠ THIS CANNOT CATCH ALL OF THEM, and the limit is worth knowing before
    # trusting it. "alki" IS in the stock dictionary and our entry agrees with
    # it (/aelki/) -- the announcer simply said "AL-kye", a local
    # pronunciation, so the /iy/ unit is really /ay/ and no dictionary
    # comparison can see it. That class needs acoustic label verification.
    # ⚠ AND DO NOT WIDEN IT to "our entry differs from stock": that is 18.3%
    # of the corpus and it removes "manteo", which is the donor that FIXED
    # "management".
    gated_uid = set()
    # ⭐ NAMED WORDS, for the cases a dictionary comparison cannot reach.
    # "alki" IS in the stock dictionary and our entry agrees with it
    # (/aelki/); the announcer said "AL-kye", so its /iy/ unit is really a
    # diphthong and "keep" comes out as "kipe". No automatic check sees that —
    # a listener did — so the escape hatch is an explicit list.
    if a.drop_words:
        # ⚠ SKIP WHOLE COMMENT LINES. Splitting the file on whitespace and
        # dropping only tokens that START with '#' turned the header prose
        # into 70 "named words" -- including "the" and "units" -- and gated
        # 20,688 units. Same bug as vb_phrasegen's word list, made twice.
        want = set()
        for line in open(a.drop_words, encoding="utf-8").read().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                want.update(w.lower() for w in line.split())
        n_w = 0
        for text, ss, se, _fn in word_recs:
            if text and text.lower() in want:
                n_w += 1
                gated_uid.update(range(ss, se + 1))
        print(f"  word gate: {n_w:,} occurrences of {len(want)} named "
              f"word(s), {len(gated_uid):,} units withheld")
    if a.drop_l2s:
        stock = set()
        for line in open(a.drop_l2s, encoding="utf-8",
                         errors="replace").read().splitlines():
            if line.strip():
                stock.add(line.split()[0].lower())
        n_w = n_u = 0
        for text, ss, se, _fn in word_recs:
            if text and text.lower() not in stock:
                n_w += 1
                n_u += se - ss + 1
                gated_uid.update(range(ss, se + 1))
        # ⚠ AND IT HAS TO REACH THE BUCKETS, NOT JUST THE ANCHORS. The first
        # version put these uids in `gated_uid` only, which the anchor filter
        # reads -- so "monterio" was correctly excluded from every anchor and
        # still sat in preselection, and "interior" came out unchanged. Both
        # paths or neither.
        n_b, n_gone_l2s = 0, 0
        for key, uids in list(buckets.items()):
            keep = [u for u in uids if u not in gated_uid]
            if keep:
                if len(keep) != len(uids):
                    n_b += len(uids) - len(keep)
                    buckets[key] = keep
                continue
            n_b += len(uids)
            n_gone_l2s += 1
            del buckets[key]
        print(f"  l2s gate: {n_w:,} word occurrences absent from the stock "
              f"dictionary, {len(gated_uid):,} units withheld "
              f"({100.0 * len(gated_uid) / max(len(units), 1):.1f}% of the "
              f"inventory); {n_b:,} removed from preselection, "
              f"{n_gone_l2s:,} group(s) dropped")
    rvc_uid = set()
    for u in units:
        nm = indx[u["file_idx"]][1] if u["file_idx"] < len(indx) else ""
        if nm.startswith("rvc_"):
            rvc_uid.add(u["uid"])
    # ⭐ ADMIT CONVERTED UNITS ONLY FOR THE PHONES SHE DOES NOT HAVE.
    #
    # ⚠⚠ THIS MUST RUN BEFORE `prefer-real` AND THE ORDER IS NOT COSMETIC.
    # Run after it, this withheld exactly ZERO units: `prefer-real` had already
    # stripped converted units out of every group that held real audio, so the
    # only groups still containing a blocked unit were groups where it was the
    # ONLY unit -- and the never-empty guard then kept all 1,794 of them. The
    # log read "0 withheld" while ~16,354 converted units stayed live across
    # every phone, which is the configuration that measured 22.2%.
    #
    # `prefer-real` is per CONTEXT GROUP and that is too generous on its own:
    # a converted /t/ still enters wherever some rare triphone of /t/ is
    # missing, which is thousands of slots she was already covering through the
    # preselection fallback chain. The gap that is REAL is per PHONE -- SIX
    # /zh/ tokens in the whole corpus, "should" once in 40,426 words. A
    # converted unit for a phone she has thousands of is competing; a converted
    # /zh/ is filling a hole nothing else can reach.
    if rvc_uid and a.rvc_phones:
        allow = {s.strip() for s in a.rvc_phones.split(",") if s.strip()}
        f2name = {v: k for k, v in pidx.items()}
        blocked = {u["uid"] for u in units
                   if u["uid"] in rvc_uid
                   and f2name.get(u["_ph"], "?") not in allow}
        gated_uid |= blocked
        n_block, n_gone = 0, 0
        for key, uids in list(buckets.items()):
            keep = [u for u in uids if u not in blocked]
            if keep:
                if len(keep) != len(uids):
                    n_block += len(uids) - len(keep)
                    buckets[key] = keep
                continue
            # ⚠ HERE, AND ONLY HERE, DELETING THE GROUP IS THE SAFE ANSWER.
            # The duration floor keeps an all-thin group because emptying it
            # walks the chain to error 7059 and SILENCE. This group exists
            # only because converted material created it: dropping the key
            # sends the slot to the one-sided and (92,c,92) groups, which are
            # unions of the remaining EXACT groups and so are full of her real
            # audio. That is precisely the behaviour before any of this
            # material existed, which is the state that measured 14.3%.
            n_block += len(uids)
            n_gone += 1
            del buckets[key]
        print(f"  rvc phone allow-list ({','.join(sorted(allow))}): "
              f"{len(blocked):,} converted units are for phones she already "
              f"has, {n_block:,} withheld; {n_gone:,} converted-only group(s) "
              f"dropped to the fallback chain")

    if rvc_uid and a.rvc_policy == "equal":
        print(f"  ⚠ rvc-policy=equal: {len(rvc_uid):,} converted units compete "
              f"with her real audio on level terms")
    if rvc_uid and a.rvc_policy == "prefer-real":
        # ⭐⭐ EXEMPT THE PHONES HER OWN AUDIO CANNOT CARRY.
        #
        # `prefer-real` drops a converted unit from any group holding ONE real
        # unit, which is right for a phone she has thousands of and wrong for
        # one she barely has: it hands the DP a single token to splice into
        # every context, and one token repeated is what a listener calls
        # disjointed. Measured with `vb_phoneinv.py --reachable`, donnafin2's
        # REACHABLE inventory against jill per 100k units: y 0.29, el 0.32,
        # b 0.42, aa 0.43, hh 0.49 -- while the converted units for exactly
        # those phones sit in the unit table unreachable (y 846 in the table,
        # 596 reachable; el 778 -> 510).
        #
        # ⚠ THIS IS NOT `--rvc-policy equal`. That admits converted material
        # for EVERY phone and measured 19.0% word error against 14.3%. The
        # exemption is per phone and deliberately short.
        eq = set()
        if a.rvc_equal_phones:
            eq = {s.strip() for s in a.rvc_equal_phones.split(",") if s.strip()}
        f2name = {v: k for k, v in pidx.items()}
        exempt = {u["uid"] for u in units
                  if u["uid"] in rvc_uid
                  and f2name.get(u["_ph"], "?") in eq} if eq else set()
        n_dropped, n_kept = 0, 0
        for key, uids in list(buckets.items()):
            real = [u for u in uids if u not in rvc_uid or u in exempt]
            if real and len(real) != len(uids):
                n_dropped += len(uids) - len(real)
                buckets[key] = real
        if exempt:
            n_kept = len(exempt)
        print(f"  real-audio-wins: {len(rvc_uid):,} converted units, "
              f"{n_dropped:,} removed from groups her own audio already "
              f"covers")
        if eq:
            print(f"  ⭐ equal-terms phones ({','.join(sorted(eq))}): "
                  f"{n_kept:,} converted units exempted -- her own audio is "
                  f"too thin to carry these")

    # ⭐ A DURATION FLOOR PER PHONE, TAKEN FROM A SHIPPED VOICE.
    #
    # "Thanks." played its stressed vowel as 5 ms + 5 ms. The engine offers no
    # defence: it plays [local_pos, local_pos+dur_like) verbatim and there is
    # no duration model anywhere in the path, so an implausible boundary IS an
    # implausible sound.
    #
    # ⚠ A FLAT CUTOFF IS WRONG IN BOTH DIRECTIONS, AND SO IS RUN LENGTH. jill
    # keeps 3.91% of her units at <=10 ms against our 0.20% -- a flap or a stop
    # closure really is that short -- and she has 58 crushed runs of >=3 to our
    # 29. Only the phone makes a 5 ms `ae` impossible while a 5 ms `dx` is fine.
    #
    # ⚠ AND WE ARE ALREADY CLEANER THAN THE VENDORS BY THIS MEASURE: units under
    # jill's own per-phone p2 floor are 1.70% of jill, 1.99% of tom and 1.37%
    # of ours. So this is NOT a quality gap being closed. The argument is
    # narrower: jill can carry bad units because her pools are deep, and ours
    # cannot -- 9.4% of our slots are offered <=1 candidate against her 4.7%,
    # and in a pool of one the bad unit is the pick. Removing ours costs 1.37%
    # of coverage and removes exactly what wins in a thin pool.
    #
    # The units are NOT deleted, only withheld from preselection: the record
    # table, uid==index, the ckls spans and uid+1 run contiguity all stay
    # exactly as they were, and the audio still plays when a neighbouring run
    # spans it. A group is never emptied -- the engine's fallback chain ends in
    # error 7059 and no audio.
    # ⭐ AND A CEILING, because three heard defects were all duration outliers
    # and one of them was LONG:
    #
    #   "management" -> "mahonagement"   a 160+160 ms /ae/ cut from the county
    #                                    name "Mahoning"; jill's ae p99 is 142
    #   "per"        -> "an"             a 12+13 ms /p/, the burst gone
    #   "you"        -> nearly absent    15 ms /y/ and 15 ms /uw/, 60 ms total
    #
    # ⚠ A p95 CEILING WAS TESTED BEFORE AND REJECTED -- "ours 4.64% above
    # jill's p95, jill herself 4.87%" -- which is the same error the /sh/ work
    # made. A p95 cannot see a 320 ms vowel any more than a median could see a
    # 10 ms fricative. The tail is where the audible ones are.
    if a.dur_floor:
        floors = phone_dur_floors(a.dur_floor, a.dur_floor_pct)
        ceils = (phone_dur_floors(a.dur_floor, a.dur_ceil_pct)
                 if a.dur_ceil_pct < 100 else {})
        f2name = {v: k for k, v in pidx.items()}
        bad = set()
        for u in units:
            nm = f2name.get(u["_ph"], "?")
            if u["dur_like"] < floors.get(nm, 0):
                bad.add(u["uid"])
            elif nm in ceils and u["dur_like"] > ceils[nm]:
                bad.add(u["uid"])
        gated_uid |= bad
        n_thin, n_gone = 0, 0
        if bad:
            for key, uids in list(buckets.items()):
                keep = [u for u in uids if u not in bad]
                if keep:
                    if len(keep) != len(uids):
                        n_thin += len(uids) - len(keep)
                        buckets[key] = keep
                    continue
                # ⚠⚠ THIS USED TO KEEP THE GROUP, and that is how a 12 ms /p/
                # reached the output while the log said the floor was applied:
                # 3,842 of 7,963 sub-floor units survived because withholding
                # them would have emptied their group. Dropping the key is the
                # better answer -- exactly as for the rvc allow-list, the
                # one-sided and (92,c,92) groups are unions of the remaining
                # EXACT groups, so the slot falls through to real units of the
                # right phone instead of being served a broken one.
                n_thin += len(uids)
                n_gone += 1
                del buckets[key]
        print(f"  duration gate ({a.dur_floor} p{a.dur_floor_pct}"
              f"-p{a.dur_ceil_pct}): {len(bad):,} units outside their own "
              f"phone's range, {n_thin:,} withheld; {n_gone:,} group(s) "
              f"dropped to the fallback chain")

    n_exact = len(buckets)
    hp_bound = 2 * len(pidx) if pidx else 92
    prsl_groups = P.with_fallbacks(buckets, hp_bound)
    prsl_blob = P.encode_prsl(prsl_groups)
    print(f"  prsl: {len(prsl_groups):,} context groups "
          f"({n_exact:,} exact + {len(prsl_groups)-n_exact:,} wide fallbacks, "
          f"hp_bound {hp_bound}), "
          f"{sum(len(c) for _k, c in prsl_groups):,} candidate slots")

    # ---- ckls / cklx anchors ----
    import vb_ckls as CK
    # ⭐ AND THE ANCHORS OBEY THE SAME GATE. An anchor is a contiguous unit
    # span; if any unit inside it was judged unfit, the whole anchor is unfit,
    # because selecting it plays that unit. Without this the gate is only half
    # applied and the log reports a clean build while the defect survives.
    if gated_uid:
        n_word0, n_syl0 = len(word_recs), len(syl_recs)
        word_recs = [r for r in word_recs
                     if not any(u in gated_uid for u in range(r[1], r[2] + 1))]
        syl_recs = [r for r in syl_recs
                    if not any(u in gated_uid for u in range(r[1], r[2] + 1))]
        print(f"  anchor gate: {n_word0 - len(word_recs):,} word and "
              f"{n_syl0 - len(syl_recs):,} syllable anchors dropped for "
              f"containing a withheld unit "
              f"({len(word_recs):,}/{len(syl_recs):,} kept)")
    ckls_groups, cklx_groups = [], []
    for gname, recs in (("_WORD_", word_recs), ("_SYL_", syl_recs)):
        post = defaultdict(list)
        for i, (text, _ss, _se, _fn) in enumerate(recs):
            post[text].append(i)
        ckls_groups.append((gname, recs))
        cklx_groups.append((gname, dict(post)))
        print(f"  {gname}: {len(recs):,} occurrences, {len(post):,} distinct")
    ckls_blob = CK.encode_ckls(ckls_groups)
    cklx_blob = CK.encode_cklx(cklx_groups)
    # Round-trip before shipping: an anchor pointing at the wrong span is a
    # whole wrong word in the output, not a subtle join artefact.
    rt = CK.decode_ckls(ckls_blob)
    ok = all(a == b for (_g1, ra), (_g2, rb) in zip(rt, ckls_groups)
             for a, b in zip(ra, rb))
    bad_s = sum(1 for _g, recs in ckls_groups for _t, ss, se, _f in recs
                if not (0 <= ss <= se < len(units))
                or units[ss]["is_first_half"] != 1
                or units[se]["is_first_half"] != 0)
    print(f"  ckls round-trip {ok}, span invariant violations {bad_s:,}")

    # ---- VIN ----
    urecs = b"".join(V.pack_unit(u, UNIT_VERSION) for u in units)
    unit_chunk = V.join_chunks([
        (b"vers", struct.pack("<I", UNIT_VERSION), b""),
        (b"data", urecs, b""),
    ])
    vin_out = V.Riff(V.read_encoded(tdir / f"{TEMPLATE}.vin"))
    vin_out.set(b"feat", build_feat(tfeat, [nm for _o, nm in indx[:-1]]))
    vin_out.set(b"unit", unit_chunk)
    cnts = tvin.get(b"cnts")
    vin_out.set(b"cnts", cnts[:8] + struct.pack("<I", len(units)))
    vin_out.set(b"prsl", prsl_blob)
    vin_out.set(b"ckls", ckls_blob)
    vin_out.set(b"cklx", cklx_blob)
    vin_bytes = vin_out.to_bytes()
    vin_out.declared = len(vin_bytes) - 8
    vin_bytes = vin_out.to_bytes()

    out = Path(a.out_dir) if a.out_dir else (REPO / "en-US" / a.voice)
    out.mkdir(parents=True, exist_ok=True)
    # Per-unit prsl key, for the join-cost pass. left = key/10000,
    # centre = (key/100)%100, right = key%100 -- everything the candidate
    # search needs to decide which joins are phonetically plausible.
    (out / f"{a.voice}.keys").write_bytes(
        np.array([u["_key"] for u in units], dtype="<u4").tobytes())
    V.write_encoded(out / f"{a.voice}.vin", vin_bytes)
    V.write_encoded(out / f"{a.voice}8.vdb", vdb_bytes)
    vcf_src = REPO / "en-US" / "jill" / "jill.vcf"
    if vcf_src.is_file():
        (out / f"{a.voice}.vcf").write_bytes(vcf_src.read_bytes())
    print(f"\nwrote {out / (a.voice + '.vin')}  {len(vin_bytes):,} B")
    print(f"wrote {out / (a.voice + '8.vdb')} {len(vdb_bytes):,} B")
    print(f"\n⚠ hash/ckls/cklx/mean/f0tr/durt are still {TEMPLATE}'s and index "
          f"{TEMPLATE}'s units. prsl is now ours, keyed as the FE queries.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
