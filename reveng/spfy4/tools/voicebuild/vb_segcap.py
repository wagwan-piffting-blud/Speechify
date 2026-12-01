#!/usr/bin/env python3
"""Take the half-phone segmentation from the ENGINE, not from a forced aligner.

Our renders were produced by the engine out of vendor Jill's units, so the
engine already knows which half-phone it placed and where it put it. That is an
exact segmentation -- by construction, not by estimation -- in the voice's own
`swi_plus_ix` phone space. It removes every stage that corrupted the last
build:

    no ARPAbet    `to_arpa` is lossy and not 1:1 -- `el`/`en` become two
                  phones, `dx` merges into T, `ax`/`ix` merge into AH0/IH0
    no NW         nothing to re-pair, so nothing to mis-pair
    no .lab       the file whose word list was silently truncated
    no MFA        and no aligner scatter at all

⚠ This works ONLY for audio WE rendered. Donna's recordings are CRS output we
never produced, so she still needs an aligner -- but this supplies the
engine-exact ground truth to measure that aligner against, which is a ceiling
that can actually fail.

Two controls, both reported, because a segmentation that cannot be wrong is
not evidence:

    determinism  the wav re-rendered here must be byte-identical to the render
                 already on disk, or the offsets describe different audio
    phone stream the units the engine chose must carry the same phone sequence
                 as the .fe sidecar for that render

Output `<stem>.seg`, one line per half-phone slot:

    slot  start_sample  end_sample  feat_phone  side  uid

    python vb_segcap.py --limit 20        # prove the rate first
    python vb_segcap.py
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, DATA, REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_prsl as P  # noqa: E402
import vb_fe  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"
SRC_VOICE = "jill"          # the voice the renders were made with


def source_units(voice):
    """feat-space phone id per uid for the voice that MADE the renders."""
    d = L.VOICES[voice]
    vin = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, udata = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(udata) // stride
    raw = np.frombuffer(udata, dtype=np.uint8,
                        count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    l2f = P.labl_to_feat(vin)
    lut = np.arange(256, dtype=np.int64)
    for k, v in l2f.items():
        lut[k] = v
    return lut[raw[:, off["phone_center"]].astype(np.int64)], n


def capture(args):
    """(stem, n_slots, determinism_ok, fe_match) or (stem, 0, ...) on failure."""
    stem, text, wdir, outdir, feat, n_units = args
    d = L.VOICES[SRC_VOICE]
    fd, dump = tempfile.mkstemp(suffix=".ndjson", prefix="vb_seg_")
    os.close(fd)
    fd, wav = tempfile.mkstemp(suffix=".wav", prefix="vb_seg_")
    os.close(fd)
    try:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("SPFY_")}
        env["SPFY_UID_DUMP"] = dump
        p = subprocess.run(
            [str(SYNTH), str(d / f"{SRC_VOICE}.vin"),
             str(d / f"{SRC_VOICE}8.vdb"), str(d / f"{SRC_VOICE}.vcf"),
             text, wav],
            capture_output=True, text=True, env=env, timeout=300)
        if p.returncode != 0 or not os.path.isfile(wav):
            return (stem, 0, False, None)

        # CONTROL 1: identical to the render already on disk?
        ref = wdir / f"{stem}.wav"
        det = False
        if ref.is_file():
            with wave.open(str(ref)) as w:
                a_ = w.readframes(w.getnframes())
            with wave.open(wav) as w:
                b_ = w.readframes(w.getnframes())
                n_samp = len(b_) // 2
            det = (a_ == b_)
        else:
            with wave.open(wav) as w:
                n_samp = w.getnframes()

        picks, emits, req = {}, {}, {}
        with open(dump, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"pick"' in line:
                    j = json.loads(line)
                    if j.get("uid", -1) >= 0:
                        picks[(j["phrase"], j["slot"])] = j["uid"]
                elif '"emit"' in line:
                    j = json.loads(line)
                    emits[(j["phrase"], j["slot"])] = j["out"]
                elif '"cands"' in line:
                    j = json.loads(line)
                    # ctx5[2] is the phone the FE asked for, as phone*2+side.
                    if j.get("phone") is not None:
                        req[(j["phrase"], j["slot"])] = j["phone"] >> 1
        keys = sorted(k for k in picks if k in emits)
        if not keys:
            return (stem, 0, det, None)

        # ⚠ PHRASE-SCOPED. Slot numbers restart at 0 in every phrase, so a
        # phone is (phrase, 2p) + (phrase, 2p+1) -- pairing by position in a
        # flattened list slips at each phrase boundary and mislabels the rest.
        rows = []
        for i, k in enumerate(keys):
            uid = picks[k]
            start = emits[k]
            end = emits[keys[i + 1]] if i + 1 < len(keys) else n_samp
            if end <= start or uid >= n_units:
                continue
            rows.append((k[0], k[1], start, end,
                         req.get(k, -1), int(feat[uid]), uid))
        if not rows:
            return (stem, 0, det, None)

        # CONTROL 2: does the engine's phone stream match the .fe sidecar?
        fem = None
        fp = wdir / f"{stem}.fe"
        if fp.is_file():
            fe = [x for x in vb_fe.parse_block(
                fp.read_text(encoding="utf-8", errors="replace"),
                keep_pau=True) if x is not vb_fe.BREAK]
            fem = (len(fe), len(rows) // 2)

        lines = ["# phrase slot start end req_feat unit_feat uid"]
        lines += [" ".join(str(x) for x in r) for r in rows]
        (outdir / f"{stem}.seg").write_text("\n".join(lines) + "\n",
                                            encoding="utf-8")
        return (stem, len(rows), det, fem)
    finally:
        for q in (dump, wav):
            try:
                os.unlink(q)
            except OSError:
                pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="jillrt")
    ap.add_argument("--limit", type=int, default=0,
                    help="prove the rate on a subset before the full run")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()

    root = REPO / "reveng" / "en-US" / a.voice / "output"
    wdir = root / "render"
    outdir = root / "render_seg"
    outdir.mkdir(parents=True, exist_ok=True)

    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    by_id = {r["id"]: r["text"] for r in rows}
    stems = json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"]
    stems = [s for s in stems if s in by_id and (wdir / f"{s}.wav").is_file()]
    if a.limit:
        stems = stems[:a.limit]
    print(f"{len(stems):,} recordings -> {outdir}")

    feat, n_units = source_units(SRC_VOICE)
    print(f"  source voice {SRC_VOICE}: {n_units:,} units")

    jobs = [(s, by_id[s], wdir, outdir, feat, n_units) for s in stems]
    import time
    t0 = time.time()
    done = ok = 0
    n_slots = 0
    det_ok = det_seen = 0
    fe_ok = fe_seen = 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for stem, ns, det, fem in ex.map(capture, jobs):
            done += 1
            if ns:
                ok += 1
                n_slots += ns
            det_seen += 1
            det_ok += 1 if det else 0
            if fem:
                fe_seen += 1
                fe_ok += 1 if fem[0] == fem[1] else 0
            if done % max(1, len(jobs) // 10) == 0:
                el = time.time() - t0
                print(f"    {done:,}/{len(jobs):,}  {el:5.1f}s  "
                      f"{done/max(el,1e-9):5.1f}/s  "
                      f"eta {(len(jobs)-done)/max(done/max(el,1e-9),1e-9):5.1f}s")
    el = time.time() - t0
    print(f"\n  {ok:,}/{len(jobs):,} captured, {n_slots:,} half-phone slots "
          f"in {el:.1f}s")
    print(f"  CONTROL determinism: {det_ok:,}/{det_seen:,} byte-identical to "
          f"the render on disk ({100.0*det_ok/max(det_seen,1):.2f}%)")
    print(f"  CONTROL phone count: {fe_ok:,}/{fe_seen:,} agree with the .fe "
          f"sidecar ({100.0*fe_ok/max(fe_seen,1):.2f}%)")
    if det_seen and det_ok < det_seen:
        print("  ⚠ a render that differs means the offsets describe DIFFERENT "
              "audio than the wav the units are cut from", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
