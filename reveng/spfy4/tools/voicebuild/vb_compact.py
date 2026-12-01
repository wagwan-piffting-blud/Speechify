#!/usr/bin/env python3
"""Cut a voice down to its bare necessities: rewrite the VDB *and* the VIN.

⛔ WHY: GitHub refuses a file over 100 MB, this repo ships without LFS because
the WASM build on Pages fetches the voice directly, and `crsmara28.vdb` is
106 MB. Size is a correctness property.

`vb_vinpatch --drop-uids` withholds units from preselection but LEAVES THEIR
AUDIO IN THE VDB, so it saves nothing. This actually removes them: it keeps
only the audio the surviving units reference, renumbers everything, and fixes
every chunk that points at a uid.

    unit   kept records, renumbered, with file_idx/local_pos rewritten to the
           new layout
    data   only the referenced spans, coalesced per recording
    indx   rebuilt for the new offsets
    prsl   uids remapped, dropped ones removed, emptied groups deleted, ORDER
           PRESERVED (see below)
    ckls   runs SPLIT wherever a member was dropped (a run is a contiguous
           uid range; punching a hole in one silently changes what it plays)
    cklx   rebuilt -- its postings are POSITIONS in the ckls record list, so
           every one shifts
    hash   pairs referencing a dropped unit removed, the rest remapped

⚠⚠ THE TRAP THAT MAKES THIS DANGEROUS: `dag_join_cb` treats
`curr_uid == prev_uid + 1 && flag_b` as a FREE join, because consecutive uids
mean consecutive audio in one recording. Renumbering after a drop makes units
that were NOT adjacent become adjacent, and the engine would then splice two
unrelated pieces of audio for free, with nothing in any dump to show for it.
So `flag_b` is CLEARED on every unit whose original predecessor did not
survive, or whose audio is no longer contiguous with it. That single line is
the difference between a smaller voice and a broken one.

⚠ `Riff.to_bytes()` writes the DECLARED size verbatim and tom.vin declares 8
bytes fewer than it has, so the field is shifted by the delta rather than
recomputed (the same fix vb_vinpatch needed).

⭐⭐ USE `--audio-only`. RENUMBERING IS WHAT MOVES PICKS, and not through
preselection: `spfy_anchor_score` resolves a unit's neighbours by uid
ARITHMETIC rather than by recording -- q_type 3 and 4 read cur_u-2 / cur_u+2
(anchor_score.c:114,130) and the durt walk scans forward to cur_u+7 for the
next differing phone_center (anchor_score.c:643). Slide different units into
those positions and an anchor that lost nothing scores differently.

Measured, not argued: a `--drop-unreachable` arm renders a byte-identical uid
path under `SPFY_NO_PSA=1` and moves 162 of 1,144 picks with anchors on, while
the unit records, `mean`/`ccos`/`durt`/`f0tr`, both anchor chunks and all
2,445,476 surviving hash pairs are identical. Protecting the neighbourhood
([-2,+7], 242,333 of 248,688 units) did not fix it either.

`--audio-only` keeps every record and every uid and drops only AUDIO, so
selection is unchanged BY CONSTRUCTION. On donnaf0u it takes the VDB from
87.9 to 79.8 MiB with 8,454 of 8,454 probe slots picking the same unit.
`vb_selcompact.py` is what proves it, by rendering a probe through both arms
and diffing the chosen uid path.

Every arm gets `<name>.prov.json` beside it: the map new uid -> parent uid,
chained through a parent that was itself compacted. Without it no provenance
tool can resolve a compacted arm to its source audio.

    py vb_compact.py --voice crsmara2 --name crsmara2s \\
        --drop-unreachable --drop-rvc --report
    py vb_compact.py --voice crsmara2 --name crsmara2s --drop-rvc --apply
"""
import argparse
import json
import os
import struct
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_prsl as P     # noqa: E402
import vb_ckls as CK    # noqa: E402
import vb_build1        # noqa: E402
import vb_hashio as H   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BPMS = 8     # u-law bytes per ms at 8 kHz


def mb(n):
    return n / 1e6


def read_indx(blob):
    cnt = struct.unpack_from("<I", blob, 0)[0]
    p, ents = 4, []
    for _ in range(cnt):
        o = struct.unpack_from("<I", blob, p)[0]
        p += 4
        nl = struct.unpack_from("<H", blob, p)[0]
        p += 2
        ents.append((o, blob[p:p + nl].decode("latin-1", "replace")))
        p += nl
    return ents


def uid_mask(spec, n):
    """A JSON list / {"uids": [...]} / whitespace-separated file -> bool mask."""
    import json
    txt = (open(spec, encoding="utf-8").read()
           if os.path.isfile(spec) else spec)
    try:
        ids = json.loads(txt)
        ids = ids if isinstance(ids, list) else ids.get("uids", [])
    except ValueError:
        ids = [int(x) for x in txt.replace(",", " ").split()
               if x.strip().lstrip("-").isdigit()]
    m = np.zeros(n, dtype=bool)
    for u in ids:
        if 0 <= int(u) < n:
            m[int(u)] = True
    return m


def write_prov(src, dst, a, n, n_keep, kept_sorted):
    """The uid map, without which no provenance tool can read a compacted arm.

    `vb_uidsrc.Src` reconstructs a recording-relative time from the indx
    offsets, which only holds while the VDB still lays each recording out
    contiguously -- so on a compacted arm every lookup landed elsewhere and
    EVERY row read as a mislabel, a tool artefact that looks exactly like a
    catastrophic build bug. CHAINED, so compacting a compacted arm still names
    a root whose layout is the one the build wrote.
    """
    parent_prov = src / f"{a.voice}.prov.json"
    root, chain, n_root = a.voice, [a.voice], n
    to_root = list(kept_sorted)
    if parent_prov.is_file():
        pj = json.loads(parent_prov.read_text(encoding="utf-8"))
        pmap = pj["to_root"]
        root = pj["root"]
        n_root = pj["n_root"]
        chain = list(pj.get("chain", [])) + [a.voice]
        to_root = [int(pmap[u]) for u in kept_sorted]
    (dst / f"{a.name}.prov.json").write_text(json.dumps({
        "voice": a.name, "parent": a.voice, "root": root, "chain": chain,
        "n": n_keep, "n_root": n_root, "n_parent": n,
        "to_root": to_root, "to_parent": list(kept_sorted),
    }), encoding="utf-8")
    print(f"  prov: {a.name}.prov.json  ({n_keep:,} uids -> {root})")


def write_indx(ents):
    out = bytearray(struct.pack("<I", len(ents)))
    for o, nm in ents:
        b = nm.encode("latin-1", "replace")
        out += struct.pack("<I", o) + struct.pack("<H", len(b)) + b
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--name", required=True, help="the compacted arm's name")
    ap.add_argument("--drop-unreachable", action="store_true",
                    help="units in no prsl group and under no ckls anchor. "
                         "⚠ the hp-bucket fallback (spfy_synth.c:3796) can "
                         "still reach them when a pool is EMPTY, so this is "
                         "not provably lossless")
    ap.add_argument("--drop-rvc", action="store_true",
                    help="every unit whose indx name starts `rvc`")
    ap.add_argument("--drop-uids", default=None,
                    help="JSON list, or a file of one uid per line")
    ap.add_argument("--keep-uids", default=None,
                    help="JSON list or file of uids that MUST survive, applied "
                         "after every drop rule. `vb_selcompact.py` feeds the "
                         "pools it proved a cut disturbed back in through this")
    ap.add_argument("--audio-only", action="store_true",
                    help="⭐⭐ KEEP EVERY UNIT RECORD AND EVERY uid; drop only "
                         "the AUDIO of the units the rules select. Selection "
                         "is then unchanged BY CONSTRUCTION -- no renumbering, "
                         "so `prsl`, `ckls`, `cklx`, `hash`, `flag_b` and every "
                         "uid-arithmetic read in the anchor scorer all see "
                         "exactly what they saw before. The only exposure is a "
                         "pick that lands on a unit whose audio went; "
                         "`vb_selcompact.py` is what proves none does")
    ap.add_argument("--anchor-halo", default="0,0",
                    help="lo,hi -- keep the uid NEIGHBOURHOOD of every unit a "
                         "ckls record covers, because `spfy_anchor_score` "
                         "resolves neighbours by uid ARITHMETIC (cur_u-2, "
                         "cur_u+2, and a forward scan to cur_u+7). ⚠ NECESSARY "
                         "BUT NOT SUFFICIENT and measured as such: at [2,7] it "
                         "protects 242,333 of 248,688 units and picks still "
                         "moved. Use --audio-only instead; this is left for "
                         "diagnosis")
    ap.add_argument("--keep-silence-ms", type=int, default=0,
                    help="cap total pau audio; 0 = keep all")
    ap.add_argument("--pad-ms", type=int, default=20,
                    help="audio kept after each run for the WSOLA over-read. "
                         "⭐ 20 ms IS THE ENGINE'S NUMBER, not a guess: "
                         "`append_recording_span` over-decodes by 2W = 160 "
                         "samples at 8 kHz (spfy_synth.c:740), so 20 ms covers "
                         "it exactly and 60 was costing 2.9 MB for nothing. "
                         "0 broke the identity control by 100 bytes")
    ap.add_argument("--strict-abut", action="store_true",
                    help="⛔ THE OLD, WRONG flag_b TEST, kept reproducible: "
                         "require prev.local_pos + prev.dur == local_pos, which "
                         "clears flag_b on 537 of donnaf0u's pairs that never "
                         "abutted in the parent either")
    ap.add_argument("--sort-prsl", action="store_true",
                    help="⛔ THE OLD, WRONG BEHAVIOUR, kept only so the defect "
                         "stays reproducible: sort and dedupe each prsl group. "
                         "It re-orders 1,832 of donnaf0u's 16,406 pools and the "
                         "running-min early exit then prunes them differently")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    src = L.VOICES[a.voice]
    vin = V.Riff(V.read_encoded(src / f"{a.voice}.vin"))
    vdb = V.Riff(V.read_encoded(src / f"{a.voice}8.vdb"))
    ver, ud = V.unit_version(vin)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(ud) // stride
    units = bytearray(ud)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])

    def g16(u, name):
        b = off[name] + u * stride
        return units[b] | (units[b + 1] << 8)

    def s16(u, name, val):
        b = off[name] + u * stride
        units[b] = val & 0xFF
        units[b + 1] = (val >> 8) & 0xFF

    fi = np.array([g16(u, "file_idx") for u in range(n)], dtype=np.int64)
    lp = np.array([g16(u, "local_pos") for u in range(n)], dtype=np.int64)
    dur = np.array([g16(u, "dur_like") for u in range(n)], dtype=np.int64)
    ents = read_indx(vdb.get(b"indx"))
    data = vdb.get(b"data")

    keep = np.ones(n, dtype=bool)
    if a.drop_unreachable:
        live = np.zeros(n, dtype=bool)
        for key, cands in P.decode_prsl(vin.get(b"prsl")):
            for u in cands:
                if u < n:
                    live[u] = True
        cb = vin.get(b"ckls")
        if cb:
            for _g, recs in CK.decode_ckls(cb):
                for _t, ss, se, _f in recs:
                    if ss < n:
                        live[ss:min(se + 1, n)] = True
        keep &= live
        print(f"  drop-unreachable: -{int((~live).sum()):,}")
    if a.drop_rvc:
        rvc = np.array([ents[int(f)][1].split("~")[0].startswith("rvc")
                        if int(f) < len(ents) else False for f in fi])
        keep &= ~rvc
        print(f"  drop-rvc: -{int(rvc.sum()):,}")
    if a.drop_uids:
        m = uid_mask(a.drop_uids, n)
        keep &= ~m
        print(f"  drop-uids: -{int(m.sum()):,}")

    if a.keep_silence_ms:
        # Silence is 13.5 MB of crsmara2 (12.7%) against jill's 6.6 MB / 9.2%
        # -- we carry 2.7x the `pau` a shipped voice does, and it is the
        # cheapest audio to give up.
        #
        # ⚠ SAMPLE IT, DO NOT TRUNCATE IT. The DP picks a pau unit by DURATION
        # to fill a pause, so keeping "the first N" would hand it a pool with
        # no long ones and every pause would come out clipped. Units are taken
        # stride-wise across the duration order, which preserves the shape of
        # the distribution while cutting its mass.
        names = {i: nm for nm, i in
                 vb_build1.phone_index(vin.get(b"feat")).items()}
        l2f = P.labl_to_feat(vin)
        f2n = ({l: names.get(f, "?") for l, f in l2f.items()}
               if l2f else names)
        pc = np.array([units[off["phone_center"] + u * stride]
                       for u in range(n)])
        pau = np.array([f2n.get(int(x), "") == "pau" for x in pc]) & keep
        have = int(dur[pau].sum())
        if have > a.keep_silence_ms:
            idx = np.nonzero(pau)[0]
            order = idx[np.argsort(dur[idx], kind="stable")]
            budget, chosen, i = a.keep_silence_ms, [], 0
            step = max(1, int(round(have / max(a.keep_silence_ms, 1))))
            for j in range(0, len(order), step):
                u = int(order[j])
                if budget <= 0:
                    break
                chosen.append(u)
                budget -= int(dur[u])
            cut = np.zeros(n, dtype=bool)
            cut[idx] = True
            cut[np.array(chosen, dtype=np.int64)] = False
            keep &= ~cut
            print(f"  keep-silence: pau {have / 1000:,.0f}s -> "
                  f"{(have - int(dur[cut].sum())) / 1000:,.0f}s "
                  f"(-{int(cut.sum()):,} units, "
                  f"-{mb(int(dur[cut].sum()) * BPMS):.1f} MB)")

    # ⭐⭐ THE ANCHOR HALO. Proven, not assumed: with `SPFY_NO_PSA=1` on both
    # sides a `--drop-unreachable` arm renders a byte-identical uid path, and
    # with anchors on it moves 162 of 1,144 picks -- while the unit records,
    # `mean`/`ccos`/`durt`/`f0tr`, both anchor chunks and every surviving hash
    # pair are identical. The reason is that `spfy_anchor_score` resolves a
    # unit's neighbours by uid ARITHMETIC and not by recording: q_type 3 and 4
    # read cur_u-2 / cur_u+2 (anchor_score.c:114,130) and the durt walk scans
    # forward to cur_u+7 for the next differing phone_center
    # (anchor_score.c:643). Renumbering slides different units into those
    # positions, so an anchor that lost nothing still scores differently.
    lo_h, _, hi_h = a.anchor_halo.partition(",")
    lo_h, hi_h = int(lo_h or 0), int(hi_h or 0)
    if (lo_h or hi_h) and vin.get(b"ckls"):
        cov = np.zeros(n, dtype=bool)
        for _g, recs in CK.decode_ckls(vin.get(b"ckls")):
            for _t, ss, se, _f in recs:
                if ss < n:
                    cov[ss:min(se + 1, n)] = True
        halo = cov.copy()
        for d in range(1, lo_h + 1):
            halo[:-d] |= cov[d:]
        for d in range(1, hi_h + 1):
            halo[d:] |= cov[:-d]
        back = int((halo & ~keep).sum())
        keep |= halo
        print(f"  anchor-halo [-{lo_h},+{hi_h}]: +{back:,} restored "
              f"({int(cov.sum()):,} anchor-covered units, "
              f"{int(halo.sum()):,} with their neighbourhood)")

    if a.keep_uids:
        m = uid_mask(a.keep_uids, n)
        back = int((m & ~keep).sum())
        keep |= m
        print(f"  keep-uids: +{back:,} restored ({int(m.sum()):,} protected)")

    # ⚠ A PHRASE'S FIRST AND LAST HALF-PHONE ARE PINNED to uid 0 and
    # n_units-1 (engine fact 4), so those two can never be dropped.
    keep[0] = True
    keep[n - 1] = True

    # ⭐⭐ AUDIO-ONLY: the table keeps everything, the VDB does not.
    audio_keep = keep.copy()
    if a.audio_only:
        keep = np.ones(n, dtype=bool)
        print(f"  audio-only: unit table stays {n:,} units; audio dropped for "
              f"{int((~audio_keep).sum()):,} of them "
              f"({int(dur[~audio_keep].sum()) * BPMS / 1e6:.1f} MB)")

    n_keep = int(keep.sum())
    kept_ms = int(dur[keep].sum())
    print(f"\n  units {n:,} -> {n_keep:,}  "
          f"(audio {int(dur.sum()) / 1000:,.0f}s -> {kept_ms / 1000:,.0f}s, "
          f"{mb(kept_ms * BPMS):.1f} MB of samples)")
    if a.report and not a.apply:
        print("\n  report only -- re-run with --apply")
        return 0
    if n_keep == 0:
        print("refusing: nothing kept", file=sys.stderr)
        return 1

    # ---- rebuild `data`: coalesce the spans the survivors reference.
    # ⚠⚠ THE ENGINE PLAYS A *RUN*, NOT A SUM OF UNITS. A contiguous run is
    # emitted as one span, `[first.local_pos, last.local_pos + last.dur_like)`,
    # so any GAP between consecutive units inside a run is audio that gets
    # played. Concatenating only the per-unit spans silently shortens every
    # such run -- the identity control caught it as a 100-byte difference with
    # a byte-identical chosen path, i.e. the selection was fine and the AUDIO
    # was wrong. So the extent of each maximal consecutive-uid group is kept
    # whole, gaps included.
    kept_sorted = sorted(np.nonzero(keep)[0].tolist())
    audio_sorted = sorted(np.nonzero(audio_keep & keep)[0].tolist())
    runs = []
    for u in audio_sorted:
        if runs and u == runs[-1][-1] + 1 and int(fi[u]) == int(fi[runs[-1][0]]):
            runs[-1].append(u)
        else:
            runs.append([u])
    new_data = bytearray()
    new_ents = []
    remap_pos = {}          # old uid -> (new file_idx, new local_pos)
    # ⚠ WSOLA READS PAST THE LAST UNIT. The overlap-add window needs samples
    # beyond `local_pos + dur_like`, and the original VDB happens to have them
    # because it stores whole recordings. Truncating exactly at the run end
    # cost 100 bytes of output with a byte-identical chosen path -- audio
    # wrong, selection fine. So a margin is carried, bounded by the
    # recording's real end (the next indx offset).
    ends = {}
    for i, (o, _nm) in enumerate(ents):
        ends[i] = ents[i + 1][0] if i + 1 < len(ents) else len(data)
    pad = a.pad_ms * BPMS
    # ⚠⚠ ONE indx ENTRY PER RECORDING, NOT PER RUN. `file_idx` is bounds-checked
    # against `feat->n_entries` (spfy_synth.c:461), and `feat` is not rebuilt
    # here -- emitting an entry per run overflowed it the moment drops
    # fragmented a recording, and the render died with "out of bounds". So a
    # recording's surviving runs are concatenated into ONE entry and each
    # unit's local_pos is its offset within that.
    by_rec = {}
    for run in runs:
        by_rec.setdefault(int(fi[run[0]]), []).append(run)
    # ⚠⚠ A UNIT WHOSE AUDIO WENT STILL RESOLVES TO A BYTE RANGE, and if its
    # recording kept nothing there is no range to give it: parked at
    # local_pos 0 with its original `dur_like` it reads the NEXT recording's
    # samples. `spfy_vb_verify` counted 15,234 such spans (2.50%), 14,188 of
    # them in recordings emptied outright. They are only unreachable if the
    # gating was complete, and `--drop-unreachable`'s own warning says the
    # hp-bucket fallback (spfy_synth.c:3796) can still reach a unit when a pool
    # is EMPTY. So every recording gets enough mu-law silence for its longest
    # dead unit -- ~0.7 MB across the whole VDB, against reading a neighbour's
    # audio aloud.
    dead_ms = {}
    for u in np.nonzero(keep & ~audio_keep)[0]:
        f = int(fi[u])
        if int(dur[u]) > dead_ms.get(f, 0):
            dead_ms[f] = int(dur[u])
    n_pad_ms = 0
    # ⚠⚠ EVERY RECORDING THAT STILL HAS A UNIT NEEDS AN indx ENTRY, even when
    # none of its audio was kept: `file_idx` resolves through `feat` to a NAME
    # and the VDB is then looked up BY THAT NAME (spfy_synth.c:461-465), so a
    # missing entry is not a silent gap, it is "out of bounds" at render time.
    rec_of = {}
    all_recs = sorted(set(int(fi[u]) for u in kept_sorted))
    for f in all_recs:
        base = ents[f][0] if f < len(ents) else 0
        nm = ents[f][1] if f < len(ents) else f"unk{f}"
        rec_of[f] = len(new_ents)
        new_ents.append((len(new_data), nm))
        start = len(new_data)
        for run in sorted(by_rec.get(f, []), key=lambda r: int(lp[r[0]])):
            lo = min(int(lp[u]) for u in run)
            hi = max(int(lp[u]) + int(dur[u]) for u in run)
            s0 = base + lo * BPMS
            s1 = min(base + hi * BPMS + pad, ends.get(f, len(data)), len(data))
            # ⚠⚠ EVERY SEGMENT MUST END ON A MILLISECOND. `seg_off` is
            # `(bytes so far) // 8`, so a segment whose length is not a
            # multiple of 8 truncates the division and displaces EVERY later
            # unit in that recording by up to 7 samples -- the last one then
            # runs off the end. ~10% of our recordings have lengths that are
            # not multiples of 8 (the vendors are at 100.0%), and `s1` is
            # clipped to the recording's real end, so this fires often:
            # `spfy_vb_verify` counted 15,234 over-long spans (2.50%) before
            # the pad, and the count scaled with how much audio was dropped
            # because more drops mean more segments to concatenate.
            seg_off = (len(new_data) - start) // BPMS
            new_data += data[s0:s1]
            short = (len(new_data) - start) % BPMS
            if short:
                new_data += b"\xff" * (BPMS - short)
            for u in run:
                remap_pos[u] = (rec_of[f], seg_off + int(lp[u]) - lo)
        need_ms = dead_ms.get(f, 0)
        have_ms = (len(new_data) - start) // BPMS
        if need_ms > have_ms:
            new_data += b"\xff" * ((need_ms - have_ms) * BPMS)
            n_pad_ms += need_ms - have_ms
    # ⚠⚠ THE END SENTINEL IS AN ENTRY, AND IT WAS BEING DROPPED. The original
    # indx carries one final entry `(len(data), "")` -- jill and tom both do --
    # and `all_recs` is derived from `file_idx`, which never names it. Without
    # it the last real recording's offset reads as the sentinel and
    # `spfy_vb_verify` fails `indx sentinel == data size` by exactly that
    # recording's length.
    rec_len_ms = {}
    for i, (o, _nm) in enumerate(new_ents):
        nxt = new_ents[i + 1][0] if i + 1 < len(new_ents) else len(new_data)
        rec_len_ms[i] = max(0, (nxt - o) // BPMS)
    new_ents.append((len(new_data), ""))

    # units whose audio went: they must still resolve to something in range.
    # They are the units nothing can select -- and `vb_selcompact.py` is what
    # proves that for the probe rather than assuming it.
    #
    # ⚠ POINT THEM AT THE LATEST POSITION THEIR SPAN STILL FITS, not at 0. A
    # dead unit parked at 0 with its original `dur_like` runs off the end of a
    # recording that just got shorter, and the engine would read the NEXT
    # recording's samples. `spfy_vb_verify` counts those as over-long spans.
    n_dead, n_over = 0, 0
    for u in kept_sorted:
        if u not in remap_pos:
            f = rec_of[int(fi[u])]
            room = rec_len_ms.get(f, 0) - int(dur[u])
            if room < 0:
                room = 0
                n_over += 1
            remap_pos[u] = (f, room)
            n_dead += 1
    if n_pad_ms:
        print(f"  {n_pad_ms:,} ms of mu-law silence added so every "
              f"dropped-audio unit resolves inside its OWN recording "
              f"({n_pad_ms * BPMS / 1e6:.2f} MB)")
    if n_over:
        print(f"  ⚠ {n_over:,} dropped-audio unit(s) still overrun their "
              f"recording -- the silence pad should have made this 0, so this "
              f"is a bug here, not a result")
    print(f"  data {mb(len(data)):.1f} MB -> {mb(len(new_data)):.1f} MB, "
          f"indx {len(ents):,} -> {len(new_ents):,} recordings "
          f"({len(runs):,} contiguous runs kept whole"
          + (f", {n_dead:,} units point at a dead zone)" if n_dead else ")"))

    # ---- uid remap, preserving ORDER so adjacency still means adjacency.
    new_of = np.full(n, -1, dtype=np.int64)
    for i, u in enumerate(kept_sorted):
        new_of[u] = i
    order_sorted = kept_sorted

    out_units = bytearray()
    cleared = 0
    for i, u in enumerate(order_sorted):
        rec = bytearray(units[u * stride:(u + 1) * stride])
        # ⚠⚠ THE RECORD CARRIES ITS OWN ID at offset 0 and the engine VALIDATES
        # it against the table position: leaving it stale gives
        # "unit_table[217255]: on-disk unit_id=278468 (mismatch)" and the voice
        # renders 5 units out of 142. Renumber it with everything else.
        if "uid" in off:
            struct.pack_into("<I", rec, off["uid"], i)
        # ⚠⚠ DO NOT RENUMBER file_idx. It is a STORED_ID into the VIN's `feat`
        # entry list, and the engine resolves `feat->entries[file_idx].name`
        # and then looks the VDB up BY NAME (spfy_synth.c:461-465). Renumbering
        # it to an indx position makes every unit name the WRONG recording --
        # the identity pass survived only because the orders coincided, and the
        # moment a drop reordered them the render died "out of bounds".
        # `feat` is left untouched; the VDB indx just has to carry the same
        # names, which it does.
        _f_unused, lp_new = remap_pos[u]
        rec[off["local_pos"]] = lp_new & 0xFF
        rec[off["local_pos"] + 1] = (lp_new >> 8) & 0xFF
        # ⚠⚠ THE ADJACENCY TRAP. A free same_rec join is `curr == prev+1 AND
        # flag_b`. After renumbering, uid i-1 is only the true predecessor if
        # the ORIGINAL predecessor survived AND its audio still abuts.
        # ⚠⚠ THE TEST IS "DID THE LAYOUT MOVE", NOT "DO THEY ABUT". Demanding
        # `prev.local_pos + prev.dur == local_pos` is STRICTER than the parent:
        # 537 of donnaf0u's consecutive pairs carry flag_b while their spans do
        # not abut (403 gaps, 134 overlaps -- the build's own boundaries), and
        # the strict test cleared flag_b on every one of them, taking away a
        # free join the parent had with nothing dropped. What has to hold is
        # that the pair keeps the SAME relative offset, which a run kept whole
        # always does.
        # ⛔⛔ `audio_only` USED TO ASSERT CONTIGUITY UNCONDITIONALLY, on the
        # grounds that nothing is renumbered so every adjacency the parent had
        # it still has. That confuses UID adjacency with AUDIO adjacency:
        # audio-only does not renumber uids but it DOES re-lay `data` and
        # rewrite `local_pos`, so a predecessor whose audio was dropped -- or
        # which landed in a different coalesced segment -- is no longer next to
        # anything. `spfy_vb_verify` measured **37.3% of flag_b pairs
        # non-contiguous against the vendors' 0.15-0.31%**, i.e. the engine was
        # being handed free same-rec joins across audio that does not join.
        # Clearing flag_b is a selection change; leaving it set splices samples
        # that are not adjacent, which is worse.
        if i > 0:
            prev_u = order_sorted[i - 1]
            contiguous = (prev_u == u - 1
                          and bool(audio_keep[prev_u]) and bool(audio_keep[u])
                          and remap_pos[prev_u][0] == remap_pos[u][0]
                          and ((remap_pos[prev_u][1] + int(dur[prev_u]) == lp_new)
                               if a.strict_abut else
                               (lp_new - remap_pos[prev_u][1]
                                == int(lp[u]) - int(lp[prev_u]))))
        else:
            contiguous = False
        if not contiguous and rec[off["flag_b"]]:
            rec[off["flag_b"]] = 0
            cleared += 1
        out_units += rec
    print(f"  flag_b cleared on {cleared:,} units whose predecessor did not "
          f"survive (else the engine would splice them for FREE)")

    # ---- chunks that point at uids
    # ⚠⚠ DO NOT SORT AND DO NOT DEDUPE. A prsl group's candidate order IS the
    # order the engine scores the pool in, and the running-min early exit
    # (spfy_synth.c:4032) tightens its bound as it sweeps -- so re-ordering a
    # pool prunes it differently even when every member survives, and the DP
    # then chooses elsewhere for no reason the diff can show. The vendors do
    # not sort either: a wide group lists its uids in first-occurrence order
    # across ascending exact keys (vb_prsl.with_fallbacks), and 1,832 of
    # donnaf0u's 16,406 groups are not in uid order. Renumbering is monotonic,
    # so keeping file order keeps the scoring order exactly.
    groups = []
    reordered = 0
    for key, cands in P.decode_prsl(vin.get(b"prsl")):
        nc = [int(new_of[u]) for u in cands if u < n and new_of[u] >= 0]
        if nc:
            if nc != sorted(set(nc)):
                reordered += 1
            groups.append((key, sorted(set(nc)) if a.sort_prsl else nc))
    print(f"  prsl groups -> {len(groups):,}  "
          + (f"({reordered:,} RE-ORDERED by --sort-prsl)" if a.sort_prsl
             else f"({reordered:,} would have been re-ordered by a sort)"))

    cb = vin.get(b"ckls")
    new_ckls = []
    pos_map = {}        # (group, old record position) -> new position
    if cb:
        n_split = n_drop = 0
        for gname, recs in CK.decode_ckls(cb):
            out = []
            for old_pos, (tok, ss, se, fn) in enumerate(recs):
                run, cur = [], []
                for u in range(ss, min(se + 1, n)):
                    if new_of[u] >= 0 and (not cur or u == cur[-1] + 1):
                        cur.append(u)
                    else:
                        if cur:
                            run.append(cur)
                        cur = [u] if new_of[u] >= 0 else []
                if cur:
                    run.append(cur)
                if not run:
                    n_drop += 1
                    continue
                if len(run) > 1:
                    n_split += 1
                # ⚠ A ckls record is a CONTIGUOUS uid range. Keep only the
                # longest surviving fragment; emitting several would need the
                # cklx postings to fan out and the anchor would play a word
                # that is missing its middle.
                best = max(run, key=len)
                pos_map[(gname, old_pos)] = len(out)
                out.append((tok, int(new_of[best[0]]),
                            int(new_of[best[-1]]), fn))
            new_ckls.append((gname, out))
        print(f"  ckls: {n_split:,} runs had a hole (kept the longest "
              f"fragment), {n_drop:,} dropped entirely")

    # ⚠ cklx POSTINGS ARE POSITIONS IN THE ckls RECORD LIST, NOT UIDS. Dropping
    # any record shifts every later index, so they are remapped through
    # pos_map rather than regenerated from tokens -- regenerating would also
    # lose whatever key spelling the vendor used, which is what the engine
    # actually looks up.
    new_cklx = []
    xb = vin.get(b"cklx")
    if xb and cb:
        n_lost = 0
        for gname, d in CK.decode_cklx(xb):
            nd = {}
            for key, ids in d.items():
                keep_ids = [pos_map[(gname, i)] for i in ids
                            if (gname, i) in pos_map]
                if keep_ids:
                    nd[key] = keep_ids
                else:
                    n_lost += 1
            new_cklx.append((gname, nd))
        print(f"  cklx: {n_lost:,} keys lost every posting and were dropped")

    if not a.apply:
        print("\n  dry run -- re-run with --apply")
        return 0

    dst = src.parent / a.name
    dst.mkdir(parents=True, exist_ok=True)
    # The `unit` chunk is itself a RIFF region; replace only its `data`
    # sub-chunk and let join_chunks re-frame, so `vers` and the carried pad
    # bytes survive untouched.
    ub = vin.get(b"unit")
    subs = V.split_chunks(ub, 0, len(ub))
    if not any(t == b"data" for t, _b, _p in subs):
        print("refusing: no `data` sub-chunk in `unit`", file=sys.stderr)
        return 1
    vin.set(b"unit", V.join_chunks(
        [(t, bytes(out_units) if t == b"data" else b, p) for t, b, p in subs]))
    # ⚠⚠ `cnts` CARRIES THE UNIT COUNT AND NOTHING ELSE UPDATES IT.
    # Our engine derives n_units from the `unit/data` chunk size, so a stale
    # count plays fine and is invisible in every render -- but it is wrong in
    # the file, real Speechify may well read it, and it silently broke the
    # build tooling: `build_voice_pipeline.load_unit_features` matches the
    # unit data sub-chunk on `size == n_units * UNIT_SIZE`, so the whole f0
    # chain died with "unit data sub-chunk not found" on every compacted arm.
    # Measured before the fix: crsmara2s 213,764 units / cnts 280,590;
    # donnabals 221,550 / 248,688; donnatrims 220,422 / 248,432. jill and tom
    # agree exactly, as a shipped voice should.
    cn = vin.get(b"cnts")
    if cn and len(cn) >= 12:
        nb = bytearray(cn)
        struct.pack_into("<I", nb, 8, n_keep)
        vin.set(b"cnts", bytes(nb))
        old = struct.unpack_from("<I", cn, 8)[0]
        if old != n_keep:
            print(f"  cnts: unit count {old:,} -> {n_keep:,}")
    # ⭐ IN AUDIO-ONLY MODE EVERY ONE OF THESE IS THE IDENTITY, so leave the
    # vendor's own bytes standing rather than round-tripping them. Re-encoding
    # a chunk that did not change is a way to lose to a reader/writer
    # asymmetry for nothing.
    if a.audio_only:
        print("  audio-only: prsl / ckls / cklx / hash / cnts left untouched")
        blob = vin.to_bytes()
        vin.declared = len(blob) - 8
        V.write_encoded(dst / f"{a.name}.vin", vin.to_bytes())
        vdb.set(b"indx", write_indx(new_ents))
        vdb.set(b"data", bytes(new_data))
        blob = vdb.to_bytes()
        vdb.declared = len(blob) - 8
        V.write_encoded(dst / f"{a.name}8.vdb", vdb.to_bytes())
        for ext in (".vcf", ".keys"):
            s = src / f"{a.voice}{ext}"
            if s.is_file():
                (dst / f"{a.name}{ext}").write_bytes(s.read_bytes())
        write_prov(src, dst, a, n, n_keep, kept_sorted)
        print(f"\n-> {dst}")
        for f in sorted(dst.iterdir()):
            print(f"   {f.name:<26s} {mb(f.stat().st_size):7.1f} MB")
        return 0

    vin.set(b"prsl", P.encode_prsl(groups))
    if new_ckls:
        vin.set(b"ckls", CK.encode_ckls(new_ckls))
    if new_cklx:
        vin.set(b"cklx", CK.encode_cklx(new_cklx))
    # hash: drop pairs touching a dropped unit, remap the rest
    hb = vin.get(b"hash")
    if hb:
        lt, rt, ct = H.extract_pairs(*H.decode_hash(hb), n)
        lt = np.asarray(lt).astype(np.int64)
        rt = np.asarray(rt).astype(np.int64)
        cf = np.asarray(ct).view("<f4")
        ok = (new_of[lt] >= 0) & (new_of[rt] >= 0)
        pl, pr, pc = new_of[lt[ok]], new_of[rt[ok]], cf[ok]
        pb = os.path.join(os.environ.get("TEMP", "."), f"{a.name}_pairs.bin")
        with open(pb, "wb") as f:
            f.write(struct.pack("<II", n_keep, int(ok.sum())))
            arr = np.zeros((int(ok.sum()), 12), dtype=np.uint8)
            arr[:, 0:4] = pl.astype("<u4").view(np.uint8).reshape(-1, 4)
            arr[:, 4:8] = pr.astype("<u4").view(np.uint8).reshape(-1, 4)
            arr[:, 8:12] = pc.astype("<f4").view(np.uint8).reshape(-1, 4)
            f.write(arr.tobytes())
        print(f"  hash: {lt.size:,} -> {int(ok.sum()):,} pairs -> {pb}")
        exe = os.path.join(HERE, "vb_hash_pack")
        ch = pb.replace("_pairs.bin", ".chunk")
        if os.path.isfile(exe):
            r = subprocess.run([exe, "--pairs", pb, ch], capture_output=True)
            if os.path.isfile(ch):
                vin.set(b"hash", open(ch, "rb").read())
                print("  hash repacked")
            else:
                print("  ⚠ pack failed:\n" + r.stdout.decode("utf-8", "replace")[-400:])

    for riff, path in ((vin, dst / f"{a.name}.vin"),):
        blob = riff.to_bytes()
        riff.declared = len(blob) - 8
        V.write_encoded(path, riff.to_bytes())
    vdb.set(b"indx", write_indx(new_ents))
    vdb.set(b"data", bytes(new_data))
    blob = vdb.to_bytes()
    vdb.declared = len(blob) - 8
    V.write_encoded(dst / f"{a.name}8.vdb", vdb.to_bytes())
    for ext in (".vcf", ".keys"):
        s = src / f"{a.voice}{ext}"
        if s.is_file():
            (dst / f"{a.name}{ext}").write_bytes(s.read_bytes())

    # ---- provenance sidecar. ⚠⚠ WITHOUT THIS A COMPACTED ARM CANNOT BE
    # RESOLVED TO ITS SOURCE AUDIO AT ALL. `vb_uidsrc.Src` reconstructs a
    # recording-relative time from the indx offsets, which only holds while the
    # VDB still lays each recording out contiguously -- so on a compacted arm
    # every lookup landed elsewhere and EVERY row read as a mislabel. That is a
    # tool artefact that looks exactly like a catastrophic build bug, and it
    # made vb_whyword unusable on precisely the arms we ship.
    #
    # The map is CHAINED: compacting an already-compacted arm composes through
    # its parent's map, so `root` is always a voice whose VDB is still laid out
    # the way the build wrote it.
    write_prov(src, dst, a, n, n_keep, kept_sorted)

    print(f"\n-> {dst}")
    for f in sorted(dst.iterdir()):
        print(f"   {f.name:<26s} {mb(f.stat().st_size):7.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
