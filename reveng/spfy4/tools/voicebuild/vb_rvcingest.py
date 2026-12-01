#!/usr/bin/env python3
"""Take Applio's converted audio back into the build as real units.

Input is `<clone_root>/en-US/donnagap/output/donnagap_rvc/*.wav` at 32 kHz,
paired with the ENGINE segmentation captured from the jill renders they were
converted from.

Four things have to happen, and three of them are easy to get wrong:

  1. RESAMPLE 32 kHz -> 8 kHz mono. The VDB is 8 kHz u-law; anything else is
     silently wrong later.
  2. CLAMP THE SEGMENTATION -- DO NOT RESCALE IT. `.seg` offsets are output
     SAMPLE positions of the JILL render. Conversion loses a CONSTANT ~19 ms
     off the tail, not a proportional stretch: fitting loss against duration
     over 191 files spanning 0.74-12.0 s gives slope -0.728 ms/s, where a
     0.5% stretch would give +5 ms/s. Every interior boundary is therefore
     already correct and only the end is missing.
     ⚠ Rescaling by the duration ratio would be actively harmful here: at
     ratio 0.995 a boundary at 8 s moves 38 ms, more than a whole half-phone,
     smearing the entire inventory to "fix" a 19 ms tail. So boundaries are
     kept as-is, spans past the converted end are clamped, and any unit left
     with no audio is dropped.
     Rejection is on ABSOLUTE loss, not ratio -- a short file losing the same
     19 ms every other file loses is not damaged, it is just short.
  3. PROVENANCE. Every ingested recording is named `rvc_<id>`, so the indx
     name carries its origin forever and any unit can be traced back. The
     standing rules: her real audio wins wherever it exists, and nothing
     RVC-derived is ever admissible as evidence about the original engine.
  4. SIDECARS. `.fe` and `.sp` come from the SAME text through the SAME synth
     -- never from host_bodies, which disagrees with the synth's FE.

⚠ DRY RUN BY DEFAULT. Nothing is written into the corpus without --apply.

    python vb_rvcingest.py                 # report what would happen
    python vb_rvcingest.py --apply
"""
import argparse
import audioop
import csv
import os
import shutil
import subprocess
import sys
import wave
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

CLONE = Path(r"/mnt/d/__crs/voice_clones/en-US/donnagap/output")
DEST = REPO / "reveng" / "en-US" / "donnart" / "output"
PREFIX = "rvc_"


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        return (w.readframes(w.getnframes()), w.getframerate(),
                w.getnchannels(), w.getsampwidth(), w.getnframes())


def to_8k_mono(raw, sr, nch, sw):
    if sw != 2:
        raw = audioop.lin2lin(raw, sw, 2)
    if nch > 1:
        raw = audioop.tomono(raw, 2, 0.5, 0.5)
    if sr != 8000:
        raw, _ = audioop.ratecv(raw, 2, 1, sr, 8000, None)
    return raw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rvc-dir", default=str(CLONE / "donnagap_rvc"))
    ap.add_argument("--seg-dir", default=str(CLONE / "seg"))
    ap.add_argument("--manifest", default=str(CLONE / "manifest.csv"))
    ap.add_argument("--dest", default=str(DEST))
    ap.add_argument("--max-loss-ms", type=float, default=60.0,
                    help="reject a file that lost more than this many ms. "
                         "The normal loss is a CONSTANT ~19 ms tail; a short "
                         "file losing that is fine, so the test is absolute, "
                         "not a ratio.")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()

    rvc, segd, dest = Path(a.rvc_dir), Path(a.seg_dir), Path(a.dest)
    if not rvc.is_dir():
        print(f"no converted audio at {rvc}", file=sys.stderr)
        return 1
    orig = {}
    text = {}
    with open(a.manifest, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            orig[row["id"]] = float(row["seconds"])
            text[row["id"]] = row["text"]

    wavs = sorted(rvc.glob("*.wav"))
    print(f"{len(wavs):,} converted files in {rvc}")
    ok, rej, miss = [], [], []
    for w in wavs:
        sid = w.stem
        if sid not in orig or not (segd / f"{sid}.seg").is_file():
            miss.append(sid)
            continue
        raw, sr, nch, sw, nf = read_wav(w)
        secs = nf / float(sr)
        loss = (orig[sid] - secs) * 1000.0
        if loss > a.max_loss_ms or loss < -a.max_loss_ms:
            rej.append((sid, orig[sid], secs, loss))
        else:
            ok.append((sid, w, secs))

    print(f"  usable {len(ok):,}   rejected on loss {len(rej):,}   "
          f"no manifest/seg {len(miss):,}")
    if rej:
        print(f"  rejected (timing structure changed, not a tail trim):")
        for sid, o, n, ms in sorted(rej, key=lambda x: -abs(x[3]))[:8]:
            print(f"    {sid:<18s} {o:7.3f}s -> {n:7.3f}s   lost {ms:7.1f} ms")
    if ok:
        ls = [(orig[s] - sec) * 1000.0 for s, _w, sec in ok]
        print(f"  tail loss ms: min {min(ls):.1f}  median "
              f"{sorted(ls)[len(ls)//2]:.1f}  max {max(ls):.1f}"
              f"   (constant, so boundaries are NOT rescaled)")

    if not a.apply:
        print("\ndry run -- nothing written. Re-run with --apply")
        return 0

    adir, sdir = dest / "audio", dest / "rvc_seg"
    adir.mkdir(parents=True, exist_ok=True)
    sdir.mkdir(parents=True, exist_ok=True)
    tdir = dest / "rvc_texts"
    tdir.mkdir(parents=True, exist_ok=True)

    n_w = n_clamp = n_drop = 0
    for sid, w, _secs in ok:
        raw, sr, nch, sw, _nf = read_wav(w)
        pcm = to_8k_mono(raw, sr, nch, sw)
        n_samp = len(pcm) // 2
        out = adir / f"{PREFIX}{sid}.wav"
        with wave.open(str(out), "wb") as o:
            o.setnchannels(1)
            o.setsampwidth(2)
            o.setframerate(8000)
            o.writeframes(pcm)
        # Boundaries stay put; only the missing tail is trimmed away.
        lines = ["# phrase slot start end req_feat unit_feat uid"]
        for ln in (segd / f"{sid}.seg").read_text(
                encoding="utf-8").splitlines():
            if not ln or ln[0] == "#":
                continue
            f_ = ln.split()
            s0, e0 = int(f_[2]), int(f_[3])
            if s0 >= n_samp:
                n_drop += 1          # unit lives entirely in the lost tail
                continue
            if e0 > n_samp:
                e0 = n_samp
                n_clamp += 1
            f_[2], f_[3] = str(s0), str(e0)
            lines.append(" ".join(f_))
        (sdir / f"{PREFIX}{sid}.seg").write_text("\n".join(lines) + "\n",
                                                 encoding="utf-8")
        (tdir / f"{PREFIX}{sid}.txt").write_text(text[sid], encoding="utf-8")
        n_w += 1
    print(f"\nwrote {n_w:,} recordings -> {adir}")
    print(f"      {n_w:,} segmentations -> {sdir}   "
          f"({n_clamp:,} units clamped at the tail, {n_drop:,} dropped)")

    # ⚠ SAME TEXT, SAME SYNTH. host_bodies' FE disagrees with the synth's and
    # mixing them put the phone stream and the sp slots on different indices
    # once already (ctx cross-check 42.18% instead of 100.00%).
    for tool in ("vb_fecap.py", "vb_spcap.py"):
        p = Path(HERE) / tool
        if not p.is_file():
            continue
        print(f"  {tool} over the ingested texts")
        subprocess.run([sys.executable, str(p), "--voice", "jill",
                        "--dir", str(adir), "--texts-dir", str(tdir),
                        "--workers", str(a.workers)], check=False)

    # ⚠ .f0 TOO, AND FORGETTING IT IS SILENT AT THE BUILD. `vb_mean_apply`
    # reads `<name>.f0` beside the wav; without it every ingested unit enters
    # the mean chunk with no pitch, voice or power statistic at all. The first
    # run of this tool omitted it and 214 indx entries came through with zero
    # audio stats -- visible only because vb_mean_apply was taught to name the
    # entries it could not resolve.
    fp = Path(HERE) / "vb_f0.py"
    if fp.is_file():
        print("  vb_f0.py over the ingested audio")
        subprocess.run([sys.executable, str(fp), "--dir", str(adir),
                        "--select", "", "--workers", str(a.workers)],
                       check=False)

    print(f"\nNow rebuild with the engine segmentation for these files:")
    print(f"  vb_build1.py --wav-dir {adir} --tg-dir {dest/'audio_tg'} "
          f"--seg-dir {sdir} --voice donnart --out-dir "
          f"{REPO/'reveng'/'en-US'/'donnart'}")
    print("  (files with a .seg use the ENGINE's boundaries; her own "
          "recordings keep their TextGrids)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
