"""Duration and pause, re-measured post-parity, on a rate-invariant statistic.

THE CONTRADICTION THIS EXISTS TO SETTLE
---------------------------------------
Three readings are on record and none was taken against the byte-exact engine:
    A1  "S4 is 8-11% longer"
    A3  "spfy is ~5% slower"
    A5  "articulation matches; S4's excess is pause"
Parity landed 2026-08-07 and fixed a join-arithmetic defect costing 5 ms at
EVERY join. Measured today: 11.0 joins/second. That is 5.5% -- the same order
as the disputed effect, from a bug alone.

⚠ THE OFFICE-RATE CONFOUND MAKES ABSOLUTE DURATION INADMISSIBLE. Each CRS
office sets its own rate, roughly 90-110%, so any raw duration ratio measures
the installation, not the engine. A uniform rate scale divides out of a RATIO,
so the primary statistic is PAUSE FRACTION (pause / total), and the run PROVES
it is invariant rather than assuming it: the same text is rendered at
SPFY_RATE 0.90 / 1.00 / 1.10 and pause fraction must not move while
articulation rate must.

⚠ BOTH ARMS THROUGH THE IDENTICAL CHAIN. Our render has true digital silence in
pauses; S4's has MP3 coding noise. A fixed threshold would find more pauses in
ours purely from that. So the spfy render goes 8k -> 16k -> LAME 3.92 -q2 -b24
-> decode before anything is measured, exactly as S4's did.

⚠ TIMING COMES FROM THE AUDIO, NEVER FROM THE ENGINE'S REPORTED POSITIONS.
out_pos() is pos/stretch, a prediction that drifts; under SPFY_RATE it is not
ground truth at all.

    python s3_s4_duration.py --pairs 60
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wb_corpus                                                  # noqa: E402

TOMSET = HERE.parent / "data" / "wb_tom_subset.json"
LAME = Path(r"/home/wags/ctmp/lame_builds/lame-3.92.exe")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
TOM = HERE.parent.parent.parent / "en-US" / "tom"
FRAME_MS = 10.0
MIN_PAUSE_MS = 120.0
DROP_DB = 30.0


def sh(c, env=None):
    subprocess.run(c, check=False, capture_output=True, env=env)


def ff(src, dst, extra):
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ac", "1"]
       + extra + [str(dst)])
    return dst.exists() and dst.stat().st_size > 4000


def chain(src8, dst):
    """spfy output through S4's own publishing chain, so both arms carry the
    same coding noise floor before any threshold is applied."""
    u16 = dst.with_name(dst.stem + "_u.wav")
    m = dst.with_suffix(".mp3")
    if not ff(src8, u16, ["-ar", "16000", "-c:a", "pcm_s16le"]):
        return False
    sh([str(LAME), "--quiet", "-m", "m", "-b", "24", "-q", "2",
        str(u16), str(m)])
    if not m.exists():
        return False
    return ff(m, dst, ["-ar", "16000", "-c:a", "pcm_s16le"])


def rd(p):
    with wave.open(str(p), "rb") as f:
        return (np.frombuffer(f.readframes(f.getnframes()),
                              dtype="<i2").astype(np.float64),
                f.getframerate())


def timing(path):
    """-> dict of total / speech / pause seconds and pause fraction.

    Leading and trailing silence are TRIMMED, not counted as pause: they are
    an artefact of where the recording was cut, not a prosodic choice."""
    x, sr = rd(path)
    n = int(sr * FRAME_MS / 1000.0)
    if len(x) < n * 20:
        return None
    fr = x[:len(x) // n * n].reshape(-1, n)
    rms = np.sqrt((fr * fr).mean(axis=1)) + 1e-9
    db = 20.0 * np.log10(rms)
    thr = np.percentile(db, 90) - DROP_DB
    voiced = db > thr
    if voiced.sum() < 10:
        return None
    a, b = int(np.argmax(voiced)), len(voiced) - int(np.argmax(voiced[::-1]))
    v = voiced[a:b]
    total = len(v) * FRAME_MS / 1000.0
    minf = int(round(MIN_PAUSE_MS / FRAME_MS))
    pause_f, runs, cur = 0, [], 0
    for s in v:
        if s:
            if cur >= minf:
                pause_f += cur
                runs.append(cur * FRAME_MS)
            cur = 0
        else:
            cur += 1
    if cur >= minf:
        pause_f += cur
        runs.append(cur * FRAME_MS)
    pause = pause_f * FRAME_MS / 1000.0
    return {"total": total, "pause": pause, "speech": total - pause,
            "pfrac": pause / total if total > 0 else np.nan,
            "npause": len(runs),
            "medpause": float(np.median(runs)) if runs else 0.0}


def render(text, out, rate=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    if rate is not None:
        env["SPFY_RATE"] = f"{rate:.3f}"
    sh([str(EXE), str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
        str(TOM / "tom.vcf"), text[:1800], str(out)], env=env)
    return out.exists()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--pairs", type=int, default=60)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    tom = {r["path"] for r in json.loads(TOMSET.read_text(encoding="utf-8"))}
    built, _sk = wb_corpus.build()
    pairs = [p for p in built if p["audio"] in tom][:a.pairs]
    print(f"{len(pairs)} matched pairs (byte-verified, Tom, verbatim text)\n")
    if len(pairs) < 12:
        return 1
    td = Path(tempfile.mkdtemp(prefix="dur_"))

    # ---- SCREEN: which statistics survive a uniform rate change? ----------
    print("INVARIANCE SCREEN -- rendering the same texts at SPFY_RATE "
          "0.90 / 1.00 / 1.10")
    screen = {}
    for rate in (0.90, 1.00, 1.10):
        pf, ar, tt = [], [], []
        for i, p in enumerate(pairs[:12]):
            r8 = td / f"scr_{rate}_{i}.wav"
            ch = td / f"scrc_{rate}_{i}.wav"
            if not render(p["text"], r8, rate) or not chain(r8, ch):
                continue
            t = timing(ch)
            if t:
                pf.append(t["pfrac"])
                ar.append(p["nwords"] / max(t["speech"], 1e-6))
                tt.append(t["total"])
        if pf:
            screen[rate] = (np.median(pf), np.median(ar), np.median(tt))
    print(f"  {'rate':>6s}{'pause frac':>13s}{'artic w/s':>12s}"
          f"{'total s':>10s}")
    for r, (p_, a_, t_) in sorted(screen.items()):
        print(f"  {r:>6.2f}{p_:>13.4f}{a_:>12.3f}{t_:>10.2f}")
    if len(screen) >= 2:
        pfs = [v[0] for v in screen.values()]
        ars = [v[1] for v in screen.values()]
        tts = [v[2] for v in screen.values()]
        pf_sw = (max(pfs) - min(pfs)) / max(np.mean(pfs), 1e-9) * 100
        ar_sw = (max(ars) - min(ars)) / max(np.mean(ars), 1e-9) * 100
        tt_sw = (max(tts) - min(tts)) / max(np.mean(tts), 1e-9) * 100
        print(f"\n  swing over the rate range:  pause frac {pf_sw:5.1f}%   "
              f"artic {ar_sw:5.1f}%   total {tt_sw:5.1f}%")
        if pf_sw > 5.0:
            print(f"  ✗ pause fraction moves {pf_sw:.1f}% under a pure rate "
                  f"change -- it is NOT\n    rate-invariant, so it cannot "
                  f"clear the office confound. STOP.")
            return 2
        print(f"  ✓ pause fraction is rate-invariant ({pf_sw:.1f}%) while "
              f"total duration moves\n    {tt_sw:.1f}%. It is admissible "
              f"against unknown per-office rates; raw duration\n    is not.")

    # ---- THE COMPARISON --------------------------------------------------
    rows = []
    for i, p in enumerate(pairs):
        s4 = td / f"s4_{i}.wav"
        if not ff(p["audio"], s4, ["-ar", "16000", "-c:a", "pcm_s16le"]):
            continue
        r8 = td / f"r_{i}.wav"
        ch = td / f"c_{i}.wav"
        if not render(p["text"], r8) or not chain(r8, ch):
            continue
        t4, t3 = timing(s4), timing(ch)
        if not t4 or not t3:
            continue
        rows.append((p, t4, t3))
    print(f"\n{len(rows)} usable pairs\n")
    if len(rows) < 10:
        return 1

    def col(f, which):
        return np.array([r[1 if which == 4 else 2][f] for r in rows],
                        dtype=float)

    print(f"{'statistic':<26s}{'S4':>10s}{'S3':>10s}{'S3/S4':>10s}")
    for f, nm in (("total", "total duration s"), ("speech", "speech s"),
                  ("pause", "pause s"), ("pfrac", "PAUSE FRACTION"),
                  ("npause", "pause count"),
                  ("medpause", "median pause ms")):
        v4, v3 = np.median(col(f, 4)), np.median(col(f, 3))
        print(f"{nm:<26s}{v4:>10.3f}{v3:>10.3f}"
              f"{(v3 / v4 if v4 else np.nan):>10.3f}")
    art4 = np.array([r[0]["nwords"] / max(r[1]["speech"], 1e-6)
                     for r in rows])
    art3 = np.array([r[0]["nwords"] / max(r[2]["speech"], 1e-6)
                     for r in rows])
    print(f"{'articulation words/s':<26s}{np.median(art4):>10.3f}"
          f"{np.median(art3):>10.3f}{np.median(art3 / art4):>10.3f}")

    pf4, pf3 = col("pfrac", 4), col("pfrac", 3)
    d = pf3 - pf4
    print(f"\nPAUSE FRACTION, paired  (the rate-invariant statistic)")
    print(f"  S4 {np.median(pf4):.4f}   S3 {np.median(pf3):.4f}   "
          f"S3-S4 median {np.median(d):+.4f}")
    n_pos = int((d > 0).sum())
    print(f"  S3 higher on {n_pos}/{len(d)} pairs")

    by = defaultdict(list)
    for p, t4, t3 in rows:
        by[p["office"]].append(t3["pfrac"] - t4["pfrac"])
    off = [(np.median(v), k, len(v)) for k, v in by.items() if len(v) >= 3]
    off.sort()
    if off:
        print(f"\n  per office (S3-S4 pause fraction), offices with n>=3:")
        for m, k, n in off:
            print(f"    {k:<6s} n={n:<3d} {m:+.4f}")
        agree = sum(1 for m, _k, _n in off if m > 0)
        print(f"  {agree}/{len(off)} offices agree in sign -- a difference "
              f"that flips sign across\n  offices is an installation "
              f"property, not an engine one.")

    print("\nREADING")
    print(f"  A1/A3 (raw duration) is NOT admissible here: total duration "
          f"moved {tt_sw:.1f}%\n  under a pure rate change, and office rate "
          f"is unknown per file.")
    if abs(np.median(d)) < 0.01:
        print(f"  A5: pause fraction differs by {np.median(d):+.4f} -- under "
              f"1 point. S3 and S4\n  spend the SAME share of the utterance "
              f"in pause. A5 is not supported.")
    elif np.median(d) < 0:
        print(f"  ⭐ A5 SUPPORTED: S4's pause fraction exceeds S3's by "
              f"{-np.median(d):.4f}\n  ({-100 * np.median(d):.1f} points of "
              f"the utterance), on a rate-invariant statistic.")
    else:
        print(f"  ⚠ OPPOSITE of A5: S3 pauses MORE than S4 by "
              f"{np.median(d):.4f}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
