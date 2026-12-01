#!/usr/bin/env python3
"""Write the f0 bytes as the POSITIONAL code they actually are, into a COPY.

What the field is, measured (`vb_f0_scale.py`, `vb_f0meaning.py`,
`vb_f0model.py`):

    NOT measured F0        tom R^2 0.30, jill R^2 0.0005 against the audio
                           the unit was cut from, at the field's own time
                           point
    A positional code      R^2 0.53 from phone + half + the four sp_*
                           position/stress columns, against a shuffled null
                           of 0.04 on groups of median size 4-6
    Predictable            HELD OUT R^2 0.479 on unseen tom units, 97.7%
                           tuple coverage
    Speaker-dependent      tom -> jill transfers at corr 0.5-0.6 in SHAPE but
                           its LEVEL does not, so a table is fitted in, and
                           applied in, ONE voice's scale

⭐ THIS IS WHY `--f0 calibrated` MEASURED 40.3% AGAINST 18.9%. It wrote
MEASURED HERTZ into a field that holds a positional prediction -- the right
field, the wrong quantity. That result is evidence against writing a
measurement there, and says nothing about writing the code itself.

We inherit TOM's `f0tr` (see vb_trees_apply.py) and TOM's template scale, so
tom's table is the self-consistent source: a unit gets the byte tom's units in
the same prosodic position carry.

What this turns on, all of it engine-native and all of it currently dead
because every byte is 0 (donnaslim: 100.0% zero on all three):

  * the JOIN curve. `dag_join_cb` gate is `curr.c6c > 20 && prev.c80 < 15 &&
    prev.c7c > 20` (c6c = f0_end, c68 = f0_mid, c78 = f0_start), and the cost
    is F0_EDGE_CHANGE_WEIGHT * curve[(f0_end - sub_off) - prev.c7c]. The curve
    is a pitch-STEP penalty -- verified minimal at zero step and rising to
    ~11.0 either side. Our VIN already carries it and our VCF already weights
    it 1.5; the gate simply never fires.
  * the ABSOLUTE cost against the f0tr CART, which is what can prefer a
    phrase-final unit for a phrase-final slot.

    python vb_f0patch.py --voice donnaslim                 # report only
    python vb_f0patch.py --voice donnaslim --out <dir>     # write the copy
"""
import argparse
import os
import shutil
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V          # noqa: E402
import vb_listen as L       # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

FEATS = ["phone_center", "is_first_half", "sp_syl_in_phrase", "sp_syl_type",
         "sp_word_in_phrase", "sp_syl_in_word"]
F0_ABSENT_MAX = 21


def load(name):
    d = L.VOICES[name]
    raw_bytes = V.read_encoded(d / f"{name}.vin")
    vin = V.Riff(raw_bytes)
    ver, ud = V.unit_version(vin)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    keys = np.column_stack([raw[:, off[f]].astype(np.int64) for f in FEATS])
    return d, raw_bytes, vin, ver, lay, raw, keys


def table(keys, y, voiced):
    """(tuples, mean-byte, voiced-rate) per feature tuple."""
    u, inv = np.unique(keys, axis=0, return_inverse=True)
    ng = len(u)
    cnt = np.bincount(inv, minlength=ng).astype(np.float64)
    vc = np.bincount(inv, weights=voiced.astype(np.float64), minlength=ng)
    sm = np.bincount(inv, weights=np.where(voiced, y, 0.0), minlength=ng)
    return u, sm / np.maximum(vc, 1), vc / np.maximum(cnt, 1)


def lookup(u, keys):
    a = np.ascontiguousarray(u).view([("", u.dtype)] * u.shape[1]).ravel()
    b = np.ascontiguousarray(keys).view(
        [("", keys.dtype)] * keys.shape[1]).ravel()
    order = np.argsort(a, kind="stable")
    pos = np.clip(np.searchsorted(a[order], b), 0, len(a) - 1)
    idx = order[pos]
    return idx, (a[idx] == b)


def vdb_tracks(voice, workers, limit=0):
    """Per-recording F0 track at 1 ms, measured from the voice's OWN VDB.

    ⚠ NOT WHAT THE VENDOR STORES. `vb_f0_scale.py` shows the shipped bytes do
    not track the audio (tom R^2 0.30, jill 0.0005), so this mode is
    deliberately UNFAITHFUL: it puts real pitch where the vendor put a
    positional code, because the engine's join curve indexes on the DIFFERENCE
    of two of these bytes and a real difference is what the audible defect is
    made of. Only defensible with the ABSOLUTE cost off (ABS_F0_WEIGHT=0),
    since that one scores the byte against tom's f0tr.
    """
    import audioop
    import struct as _st
    from concurrent.futures import ProcessPoolExecutor

    d = L.VOICES[voice]
    r = V.Riff(V.read_encoded(d / f"{voice}8.vdb"))
    data, ix = r.get(b"data"), r.get(b"indx")
    n = _st.unpack_from("<I", ix, 0)[0]
    p, ents = 4, []
    for _ in range(n):
        off = _st.unpack_from("<I", ix, p)[0]
        p += 4
        nl = _st.unpack_from("<H", ix, p)[0]
        p += 2
        p += nl
        ents.append(off)
    jobs = []
    for i in range(len(ents) - 1):
        if ents[i + 1] > ents[i]:
            jobs.append((i, data[ents[i]:ents[i + 1]]))
    if limit:
        jobs = jobs[:limit]
    print(f"  measuring F0 over {len(jobs):,} recordings, {workers} workers")
    out = {}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for i, f0 in ex.map(_f0_track, jobs, chunksize=4):
            if f0 is not None:
                out[i] = f0
    return out


def _f0_track(job):
    import audioop
    import numpy as _np
    import pyworld as pw
    i, pcm = job
    x = _np.frombuffer(audioop.ulaw2lin(pcm, 2),
                       dtype="<i2").astype(_np.float64) / 32768.0
    if x.size < 400:
        return i, None
    f0, _t = pw.harvest(x, 8000, frame_period=1.0, f0_floor=60.0,
                        f0_ceil=400.0)
    return i, f0.astype(_np.float32)


def f0_columns(voice, mode, src="tom", workers=12, limit_recs=0, quiet=False,
               vthresh=0.5):
    """(n,3) uint8 f0_start/end/mid for `voice`. Split out of main() so a
    composite patcher can get the columns without writing a file."""
    _sd, _sb, _sv, sver, slay, sraw, skeys = load(src)
    _d, _rb, _vin, ver, lay, raw, keys = load(voice)
    if ver != sver:
        raise SystemExit(f"{voice} is v{ver}, {src} is v{sver}: the f0 triple "
                         f"sits at a different offset")
    out = np.zeros((len(raw), 3), dtype=np.uint8)

    if mode == "acoustic":
        off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
        fidx = (raw[:, off["file_idx"]].astype(np.int64)
                | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8))
        lp = (raw[:, off["local_pos"]].astype(np.int64)
              | (raw[:, off["local_pos"] + 1].astype(np.int64) << 8))
        dl = (raw[:, off["dur_like"]].astype(np.int64)
              | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))
        tracks = vdb_tracks(voice, workers, limit_recs)
        hz = np.zeros((len(raw), 3), dtype=np.float64)
        # ⚠⚠ POINT-SAMPLING THE TRACK IS WHY 42.5% OF OUR *VOICED* UNITS CAME
        # OUT ZERO, AGAINST jill's 7.1% AND tom's 9.0%.
        #
        # `t[at]` reads ONE instant. A voiced half-phone spans several frames
        # and a tracker returns 0 on any frame it is unsure about, so a single
        # dropout at the sampled instant zeroed the whole unit -- and a zero
        # `f0_start` costs the hardcoded `w_f0_miss` = 5.0 (anchor_score.c:
        # 1176, NOT VCF-settable). That penalty then dominated everything:
        # after the first patch the f0 term decided 51.4% of slots against
        # jill's 19.2%, crowding `ccos` down from 47% to 24%.
        #
        # Take the MEDIAN OF THE VOICED FRAMES in a window instead. A unit
        # with any voiced frame gets a value; one with none stays zero, which
        # is what makes the unvoiced side come out right too -- we were also
        # assigning F0 to unvoiced units the vendors leave at zero (46.1% zero
        # against their 70-79%).
        W = 10          # ms either side; the track is per-ms
        for u in range(len(raw)):
            t = tracks.get(int(fidx[u]))
            if t is None:
                continue
            for k, at in enumerate((int(lp[u]), int(lp[u] + dl[u]),
                                    int(lp[u] + dl[u] // 2))):
                a0 = max(0, at - W)
                a1 = min(t.size, at + W + 1)
                if a1 <= a0:
                    continue
                w = t[a0:a1]
                w = w[w > 0]
                if w.size:
                    hz[u, k] = float(np.median(w))
        ref = sraw[:, slay["f0"] + 2].astype(np.float64)
        ref = ref[ref > 0]
        ours = hz[hz > 0]
        slope = ref.std() / (ours.std() or 1.0)
        offset = np.median(ref) - slope * np.median(ours)
        if not quiet:
            print(f"  f0 scale: stored = {slope:.4f} * Hz + {offset:.2f}")
        for fi in range(3):
            v = hz[:, fi]
            out[:, fi] = np.where(v > 0,
                                  np.clip(np.rint(slope * v + offset),
                                          F0_ABSENT_MAX + 1, 255),
                                  0).astype(np.uint8)
    else:
        for fi in range(3):
            y = sraw[:, slay["f0"] + fi].astype(np.float64)
            voiced = y > 0
            u, mean, vrate = table(skeys, y, voiced)
            idx, hit = lookup(u, keys)
            pred = np.where(hit, mean[idx], np.median(y[voiced]))
            pv = np.where(hit, vrate[idx], 1.0)
            val = np.clip(np.rint(pred), F0_ABSENT_MAX + 1,
                          255).astype(np.uint8)
            # ⚠ THE THRESHOLD ONLY MOVES THE *UNVOICED* SIDE IN PRACTICE, AND
            # THAT SIDE REACHES THE ENGINE BY ONE ROUTE ONLY. The f0 TARGET
            # cost is gated on the voicing table -- anchor_score.c:1074,
            # `v_active = av->voicing[self_hpc] != 0` -- so for an unvoiced
            # half-phone class the term is skipped whatever the byte says. The
            # bytes on unvoiced units are read only by the JOIN F0-edge curve
            # (`dag_join_cb`, gate `curr.c6c > 20 && prev.c80 < 15 &&
            # prev.c7c > 20`). Lower the threshold to write a byte on more of
            # them; tom, whose table this is fitted from, zeroes 79.2%.
            out[:, fi] = np.where(pv < vthresh, 0, val).astype(np.uint8)
        # ⭐⭐ HYBRID: the vendor's ZERO CONVENTION, our REAL VALUES.
        #
        # Each mode carries exactly the half the other lacks, measured:
        #
        #   acoustic    real per-unit variation, but 40.7% of VOICED units
        #               come out zero against jill's 7.1% -- because a
        #               half-phone at a voiced boundary genuinely has no
        #               periodicity, while HER byte is a positional code, not
        #               a measurement (jill R^2 0.0005 vs actual pitch). Every
        #               one of those zeros pays the hardcoded w_f0_miss = 5.0,
        #               which made the term decide 51% of slots to her 19%.
        #   positional  reproduces her zero pattern by construction (5.8%
        #               voiced), but it predicts a per-context-key MEAN, so
        #               candidates sharing a key get identical bytes -- 53.5%
        #               of slots flat and the term decides only 8.1%.
        #
        # So take the MASK from positional and the VALUE from acoustic.
        if mode == "hybrid":
            ac = f0_columns(voice, "acoustic", src=src, workers=workers,
                            limit_recs=limit_recs, quiet=True)
            keep = out > 0                      # the vendor's voicing pattern
            out = np.where(keep & (ac > 0), ac, out).astype(np.uint8)
    if not quiet:
        print(f"  f0 ({mode}): zero {np.mean(out[:, 0] == 0):.1%}/"
              f"{np.mean(out[:, 1] == 0):.1%}/{np.mean(out[:, 2] == 0):.1%}, "
              f"gate-eligible {np.mean(out[:, 1] > 20):.1%}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnaslim")
    ap.add_argument("--mode", default="positional",
                    choices=("positional", "acoustic", "hybrid"))
    ap.add_argument("--workers", type=int,
                    default=min(24, (os.cpu_count() or 8)))
    ap.add_argument("--limit-recs", type=int, default=0,
                    help="acoustic mode: measure only the first N recordings, "
                         "to prove the rate before committing to all of them")
    ap.add_argument("--from-voice", dest="src", default="tom",
                    help="voice whose positional table and scale are used")
    ap.add_argument("--out", default=None,
                    help="directory for the patched copy; omit to report only")
    ap.add_argument("--name", default=None,
                    help="name of the patched voice (default <voice>f0)")
    a = ap.parse_args()

    _sd, _sb, _sv, sver, slay, sraw, skeys = load(a.src)
    d, raw_bytes, vin, ver, lay, raw, keys = load(a.voice)
    if ver != sver:
        print(f"⚠ {a.voice} is v{ver} and {a.src} is v{sver}; the f0 triple "
              f"sits at a different offset. Refusing.")
        return 2

    print(f"source table: {a.src} v{sver}")
    # The zero/nonzero split first -- is "voiced" a property of the phone?
    sv0 = sraw[:, slay["f0"]].astype(np.int64)
    svoiced = sv0 > 0
    ph = sraw[:, 0x14].astype(np.int64) * 2 + sraw[:, 0x15].astype(np.int64)
    rate = np.bincount(ph, weights=svoiced.astype(float),
                       minlength=ph.max() + 1) / np.maximum(
                           np.bincount(ph, minlength=ph.max() + 1), 1)
    decisive = float(np.mean((rate[ph] < 0.05) | (rate[ph] > 0.95)))
    print(f"  voiced/unvoiced is decided by (phone, half) for "
          f"{decisive:.1%} of units")

    out_raw = raw.copy()

    if a.mode == "acoustic":
        off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
        fidx = (raw[:, off["file_idx"]].astype(np.int64)
                | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8))
        lp = (raw[:, off["local_pos"]].astype(np.int64)
              | (raw[:, off["local_pos"] + 1].astype(np.int64) << 8))
        dl = (raw[:, off["dur_like"]].astype(np.int64)
              | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))
        import time as _t
        t0 = _t.time()
        tracks = vdb_tracks(a.voice, a.workers, a.limit_recs)
        print(f"  {len(tracks):,} tracks in {_t.time() - t0:.0f}s")
        hz = np.zeros((len(raw), 3), dtype=np.float64)
        for u in range(len(raw)):
            t = tracks.get(int(fidx[u]))
            if t is None:
                continue
            for k, at in enumerate((int(lp[u]), int(lp[u] + dl[u]),
                                    int(lp[u] + dl[u] // 2))):
                if 0 <= at < t.size:
                    hz[u, k] = t[at]
        # Onto the TEMPLATE's stored distribution: the curve indexes on a
        # difference of bytes, so the scale sets the cost-per-semitone and a
        # raw-Hz byte would put every step off the end of the 100-point curve.
        ref = sraw[:, slay["f0"] + 2].astype(np.float64)
        ref = ref[ref > 0]
        ours = hz[hz > 0]
        slope = ref.std() / (ours.std() or 1.0)
        offset = np.median(ref) - slope * np.median(ours)
        print(f"  scale: stored = {slope:.4f} * Hz + {offset:.2f}   "
              f"(ours med {np.median(ours):.1f} Hz sd {ours.std():.1f}; "
              f"tom med {np.median(ref):.0f} sd {ref.std():.2f})")
        for fi, fname in enumerate(("f0_start", "f0_end", "f0_mid")):
            v = hz[:, fi]
            val = np.where(v > 0,
                           np.clip(np.rint(slope * v + offset),
                                   F0_ABSENT_MAX + 1, 255), 0).astype(np.uint8)
            out_raw[:, lay["f0"] + fi] = val
            nz = val[val > 0]
            print(f"  {fname:9s} zero {np.mean(val == 0):5.1%}  "
                  f"median {int(np.median(nz)) if nz.size else 0:3d}  "
                  f"sd {nz.std() if nz.size else 0:.2f}")
    else:
        for fi, fname in enumerate(("f0_start", "f0_end", "f0_mid")):
            y = sraw[:, slay["f0"] + fi].astype(np.float64)
            voiced = y > 0
            u, mean, vrate = table(skeys, y, voiced)
            idx, hit = lookup(u, keys)
            pred = np.where(hit, mean[idx], np.median(y[voiced]))
            pv = np.where(hit, vrate[idx], 1.0)
            val = np.clip(np.rint(pred), F0_ABSENT_MAX + 1,
                          255).astype(np.uint8)
            # A tuple tom leaves unvoiced stays unvoiced here: the field's own
            # "absent" convention, not an invented one.
            val = np.where(pv < 0.5, 0, val).astype(np.uint8)
            out_raw[:, lay["f0"] + fi] = val
            print(f"  {fname:9s} coverage {hit.mean():6.1%}  "
                  f"zero {np.mean(val == 0):5.1%} "
                  f"(tom {np.mean(~voiced):5.1%})  "
                  f"median {int(np.median(val[val > 0])):3d} "
                  f"(tom {int(np.median(y[voiced])):3d})  "
                  f"sd {val[val > 0].std():.2f} (tom {y[voiced].std():.2f})")

    ge = float(np.mean(out_raw[:, lay["f0"] + 1] > 20))
    gm = float(np.mean(out_raw[:, lay["f0"] + 2] >= 21))
    print(f"\n  gate after patch: f0_end > 20 {ge:.1%}, f0_mid >= 21 {gm:.1%}"
          f"   (was 0.0% / 0.0%)")

    if not a.out:
        print("\nreport only -- pass --out <dir> to write the patched copy")
        return 0

    name = a.name or (a.voice + "f0")
    outdir = os.path.join(a.out, name)
    os.makedirs(outdir, exist_ok=True)
    # Rebuild the unit chunk with ONLY those three columns changed.
    unit = vin.get(b"unit")
    subs = V.split_chunks(unit, 0, len(unit))
    newsub = []
    for tag, body, pad in subs:
        if tag == b"data":
            nb = out_raw.tobytes()
            assert len(nb) == len(body), (len(nb), len(body))
            newsub.append((tag, nb, pad))
        else:
            newsub.append((tag, body, pad))
    # join_chunks carries each sub-chunk's own pad byte rather than assuming
    # zero, which is what keeps a rewritten VIN byte-identical away from the
    # three columns this tool exists to change.
    assert vin.set(b"unit", V.join_chunks(newsub))
    V.write_encoded(os.path.join(outdir, f"{name}.vin"), vin.to_bytes())
    for ext in ("8.vdb", ".vcf", ".keys"):
        src = d / f"{a.voice}{ext}"
        if src.is_file():
            shutil.copy2(src, os.path.join(outdir, f"{name}{ext}"))
    # SELF-CHECK. A summary table showing the other fields "unchanged" is not
    # proof; read the written file back and name every byte COLUMN that
    # differs. Anything outside the f0 triple means this tool did more than it
    # says, and the arm would not be a controlled comparison.
    # The arm was created after import, so re-run discovery before reading it
    # back -- vb_listen.VOICES is a snapshot taken at import time.
    L.VOICES = L.discover()
    _d2, _rb2, _v2, ver2, lay2, raw2, _k2 = load(name)
    if raw2.shape != raw.shape:
        print(f"⚠ readback shape {raw2.shape} != {raw.shape}")
        return 1
    diff = np.where((raw2 != raw).any(axis=0))[0]
    want = {lay["f0"], lay["f0"] + 1, lay["f0"] + 2}
    extra = sorted(set(diff.tolist()) - want)
    print(f"\n  readback: byte columns that differ = "
          f"{sorted(diff.tolist())} (expected {sorted(want)})")
    print(f"  {'OK -- only the f0 triple changed' if not extra else '⚠ ALSO CHANGED: ' + str(extra)}")
    print(f"\n-> {outdir}")
    return 0 if not extra else 1


if __name__ == "__main__":
    sys.exit(main())
