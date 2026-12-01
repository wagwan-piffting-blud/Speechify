"""Point the corpus-search instrument at REAL Speechify 4 audio.

WHAT IS DIFFERENT HERE, AND WHY IT NEEDS ITS OWN CONTROLS
---------------------------------------------------------
`provenance_spike.py` measured recovery against manufactured ground truth: our
own engine, forced to a known selection, so every answer was checkable. Real S4
audio has NO ground truth and NO dump, so:

  * probes cannot be placed at unit starts -- there is nothing to read them
    from. Windows are slid BLIND across the audio at a fixed hop.
  * accuracy cannot be computed at all. Only MATCH QUALITY can.

So this measures a distribution, not a score, and it leans entirely on
controls:

    ours_clean     our render, no channel      -- the ceiling
    ours_channel   our render, S4 mp3 chain    -- THE comparison for S4
    s4             the real S4 recording
    s4_reversed    time-reversed S4            -- NULL, must score LOW

⭐ THE QUESTION THIS ANSWERS, and it is a headline either way:

If S4 concatenates the same recordings the way S3 does, its blind-window match
quality should look like `ours_channel` -- because a match is then a verbatim
excerpt and normalised cross-correlation goes to 1.0. Measured on our own clean
render, unit-level NCC is **median 1.0000, 62.6% bit-identical**.

  match quality ~= ours_channel  => S4 is verbatim VDB concatenation.
                                    Its unit choices are then READABLE, and
                                    every recovered uid is an identity claim.
  match quality << ours_channel  => S4 MODIFIES units after selecting them,
                                    which S3 provably never does. That is a
                                    major finding about what changed, and it
                                    also explains why timbre differs.

⚠ `ours_channel` is the honest comparator, not `ours_clean`. The S4 reference
arrived through an mp3 chain; comparing it against our unchannelled render
would charge S4 for the codec.

⚠ A blind window straddling a join is NOT verbatim (the concatenator crossfades
~80 samples), so a healthy distribution is bimodal -- a verbatim mode near 1.0
plus a junk mode from boundary-straddling windows. Read the HIGH mode and the
share in it, not the mean.

    python provenance_s4.py --stems NWS_Warning --max-windows 600
    python provenance_s4.py                      # all refs
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import vin_units                                            # noqa: E402
import vdb_uid                                              # noqa: E402
import vdb_fast                                             # noqa: E402

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
VIN, VDB, VCF = TOM / "tom.vin", TOM / "tom8.vdb", TOM / "tom.vcf"
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
REFDIR = Path(r"/home/wags/ctmp/extra_refs")
WORK = Path(r"/home/wags/ctmp/provenance_s4")
SR = 8000
STEMS = ("NWS_Warning", "CYSHWRRKS", "INDHWONW1", "doppler_radar")

PLEN = 320      # 40 ms window
HOP = 160       # 20 ms hop
SILENCE_RMS = 120.0     # skip near-silent windows: they match everywhere


def load_wav(p):
    with wave.open(str(p), "rb") as f:
        sr, nch, sw = f.getframerate(), f.getnchannels(), f.getsampwidth()
        raw = f.readframes(f.getnframes())
    if sw != 2:
        raise RuntimeError(f"{p}: expected 16-bit PCM")
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    if nch > 1:
        x = x.reshape(-1, nch).mean(1)
    if sr != SR:
        from scipy import signal as sg
        x = sg.resample_poly(x, SR, sr)
    return x


def render(text, out_wav, dump=None, rate=None):
    env = dict(os.environ)
    if dump:
        env["SPFY_UID_DUMP"] = str(dump)
    if rate:
        env["SPFY_RATE"] = str(rate)
    subprocess.run([str(EXE), str(VIN), str(VDB), str(VCF), text,
                    str(out_wav)], capture_output=True, check=False,
                   env=env, timeout=900)
    return out_wav


def s4_channel(src, dst):
    """Verified against the original: examples/NWS_Warning.mp3 really is
    44.1 kHz stereo 128 kbps, so these parameters are read off the artefact,
    not guessed."""
    mp3 = Path(str(dst) + ".mp3")
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(src),
                    "-ac", "2", "-ar", "44100", "-b:a", "128k", str(mp3)],
                   check=False)
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3),
                    "-ac", "1", "-ar", str(SR), str(dst)], check=False)
    return dst


def write_wav(path, x, sr):
    x = np.clip(np.rint(x), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes(x.tobytes())
    return path


def channel_with_upsampler(x8, tmpdir, tag, kind):
    """The SAME chain, but with the 8 -> 44.1 kHz step done OUR way.

    ⚠ THE CONFOUND THIS BOUNDS. Our comparison arm round-trips through
    ffmpeg's resampler in BOTH directions, so its filters match by
    construction. S4's file went 8 kHz -> 44.1 kHz through an unknown
    resampler in 2002 before anyone encoded it. If a plausible bad upsampler
    destroys sample-exactness on its own, then "S4 is not verbatim" is a
    statement about the production chain, not about the engine.

    Bounded the way the 8 kHz question was (findings section 1.2): don't
    guess which resampler, bracket the range. `zoh` is the worst plausible
    one, `linear` a common cheap one.
    """
    n_out = int(len(x8) * 44100 / SR)
    idx = np.arange(n_out) * (SR / 44100.0)
    if kind == "zoh":
        up = x8[np.clip(idx.astype(np.int64), 0, len(x8) - 1)]
    elif kind == "linear":
        up = np.interp(idx, np.arange(len(x8)), x8)
    else:
        raise ValueError(kind)
    w = write_wav(Path(tmpdir) / f"{tag}_up.wav", up, 44100)
    mp3 = Path(tmpdir) / f"{tag}_up.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(w),
                    "-ac", "2", "-ar", "44100", "-b:a", "128k", str(mp3)],
                   check=False)
    dst = Path(tmpdir) / f"{tag}_up8.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3),
                    "-ac", "1", "-ar", str(SR), str(dst)], check=False)
    return dst


def read_emits(path):
    out = []
    for line in Path(path).read_text(encoding="utf-8",
                                     errors="replace").splitlines():
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("t") == "emit":
            out.append((int(r["uid"]), int(r["out"])))
    return out


def windows(x, max_n):
    """Blind sliding windows, skipping near-silence.

    Silence is excluded deliberately: a quiet window correlates with every
    quiet stretch of a 124-minute corpus, so it would report a confident
    match that means nothing and inflate every statistic here.
    """
    P, A = [], []
    for a0 in range(0, max(0, len(x) - PLEN), HOP):
        w = x[a0:a0 + PLEN]
        if float(np.sqrt(np.mean(w.astype(np.float64) ** 2))) < SILENCE_RMS:
            continue
        P.append(w.astype(np.float32))
        A.append(a0)
        if len(P) >= max_n:
            break
    return P, A


def truth_map(emits, n_samples, units):
    """Output sample -> uid, from the engine's own emit positions."""
    m = np.full(n_samples, -1, dtype=np.int64)
    for k, (uid, out) in enumerate(emits):
        end = emits[k + 1][1] if k + 1 < len(emits) else n_samples
        if uid >= len(units):
            continue
        a, b = max(0, out), min(n_samples, max(0, end))
        if b > a:
            m[a:b] = uid
    return m


def report(tag, vals, extra=""):
    v = np.asarray(vals, float)
    if not len(v):
        print(f"  {tag:>14s}  no windows")
        return
    print(f"  {tag:>14s}  n={len(v):5d}   NCC p10 {np.percentile(v,10):.3f}"
          f"  p50 {np.median(v):.3f}  p90 {np.percentile(v,90):.3f}"
          f"   >=0.90 {100*(v>=0.90).mean():5.1f}%"
          f"  >=0.99 {100*(v>=0.99).mean():5.1f}%{extra}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stems", default="NWS_Warning")
    ap.add_argument("--max-windows", type=int, default=600)
    ap.add_argument("--rate", type=float, default=0.91,
                    help="SPFY_RATE for the stretch control arm; 0.91 is the "
                         "value that matches S4's duration")
    a = ap.parse_args()

    WORK.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="s4_", dir=str(WORK)))
    units, _n = vin_units.load_units(VIN)
    res = vdb_uid.UidResolver(VIN, VDB)
    searcher = vdb_fast.VdbSearcher(str(VDB), probe_len=PLEN, verbose=True)

    for stem in [s for s in a.stems.split(",")
                 if (REFDIR / f"{s}.wav").exists()]:
        text = (REFDIR / f"{stem}.crs.txt").read_text(
            encoding="utf-8").strip()
        print(f"\n=== {stem} ===")
        dump = tmp / f"{stem}.jsonl"
        render(text, tmp / f"{stem}.wav", dump=dump)
        ours = load_wav(tmp / f"{stem}.wav")
        ours_ch = load_wav(s4_channel(tmp / f"{stem}.wav",
                                      tmp / f"{stem}_ch.wav"))
        s4 = load_wav(REFDIR / f"{stem}.wav")
        emits = read_emits(dump)
        tmap = truth_map(emits, len(ours), units)
        print(f"  ours {len(ours)/SR:.1f}s   ours_ch {len(ours_ch)/SR:.1f}s   "
              f"S4 {len(s4)/SR:.1f}s   ({len(emits)} emits)")

        # ⭐ THE CONFOUND CONTROL. S4 runs ~9% longer than we do, and if that
        # is realised by time-stretching the units then verbatim matching
        # dies -- WSOLA overlap-add rewrites the samples. Our own engine can
        # produce exactly that (SPFY_RATE=0.91 matches S4's duration with
        # selection BIT-IDENTICAL, memory: reference_spfy_rate_lever), so the
        # hypothesis is testable with no guessing: if our STRETCHED render
        # lands on S4's match-quality distribution, the drop is the stretch,
        # not S4 modifying its unit choices.
        render(text, tmp / f"{stem}_r.wav", rate=a.rate)
        ours_rate_ch = load_wav(s4_channel(tmp / f"{stem}_r.wav",
                                           tmp / f"{stem}_r_ch.wav"))
        print(f"  ours@rate={a.rate} {len(ours_rate_ch)/SR:.1f}s "
              f"(S4 {len(s4)/SR:.1f}s)")
        # Bound the unknown upsampler in S4's own production chain.
        ours_zoh = load_wav(channel_with_upsampler(ours, tmp, f"{stem}_zoh",
                                                   "zoh"))
        ours_lin = load_wav(channel_with_upsampler(ours, tmp, f"{stem}_lin",
                                                   "linear"))
        arms = (("ours_clean", ours, True),
                ("ours_channel", ours_ch, True),
                ("ours_up_linear", ours_lin, False),
                ("ours_up_zoh", ours_zoh, False),
                ("ours_rate_ch", ours_rate_ch, False),
                ("s4", s4, False),
                ("s4_reversed", s4[::-1].copy(), False))
        for tag, x, has_truth in arms:
            P, A = windows(x, a.max_windows)
            if not P:
                print(f"  {tag:>14s}  no windows")
                continue
            v, pos = searcher.search(np.asarray(P), progress=False)
            extra = ""
            if has_truth:
                # A blind window can straddle two units; count a hit if the
                # recovered uid is ANY unit the window overlaps.
                ok = 0
                conf = 0
                for i, a0 in enumerate(A):
                    got = res.uid_at_sample(int(pos[i]))
                    if got is None:
                        continue
                    seg = tmap[a0:min(len(tmap), a0 + PLEN)]
                    if int(got) in np.unique(seg[seg >= 0]):
                        ok += 1
                        if v[i] >= 0.90:
                            conf += 1
                nhi = int((np.asarray(v) >= 0.90).sum())
                extra = (f"   uid-hit {100.0*ok/len(P):5.1f}%"
                         f"   (of >=0.90: {100.0*conf/max(1,nhi):5.1f}%)")
            report(tag, v, extra)
    return 0


if __name__ == "__main__":
    sys.exit(main())
