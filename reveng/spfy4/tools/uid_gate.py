"""PHASE 0 GATE: can a unit be identified from audio AFTER the real channel?

THE IDEA UNDER TEST (user's): we cannot read S4's UIDs directly, but we may be
able to decide whether S4's unit for a slot is the SAME as the one 3.0.5
picked -- and if not, which pool candidate it actually is. That is a
closed-set decision, not open-set recovery, and a far easier problem.

⚠ BUT IT IS WORTHLESS UNTIL THE INSTRUMENT IS SHOWN TO WORK ON KNOWN
GROUND TRUTH. This file does ONLY that, with no S4 audio anywhere:

    render text -> we KNOW every unit's true source (file, lp) from the trace
    cut each unit out of OUR OWN render
    ask VdbSearcher where it came from
    -> if it does not land on the true unit, the method is dead

Then repeat through the ACTUAL channel the direct corpus went through
(16 kHz mono 24 kbps MP3) and measure what the codec costs. This is the part
that was impossible before: off-air could never be simulated
([[reference_s3_vs_s4_measurement_deadends]]), but an MP3 encode is
deterministic and exactly reproducible, so the ceiling is measurable rather
than guessed.

⚠ THREE WAYS THIS TEST COULD FLATTER ITSELF, all controlled here:
  1. Self-probe triviality -- a segment cut from the render is not literally a
     slice of the VDB (WSOLA, crossfades, gain), so `--check-verify` runs
     VdbSearcher.verify() separately to keep the two claims apart.
  2. Boundary knowledge -- we use OUR exact boundaries, which S4 will never
     afford. `--jitter N` re-runs with boundaries perturbed by N ms to price
     the alignment error we WILL face.
  3. No chance floor -- `--null` scores each probe against a WRONG unit's
     position to show what a miss looks like.

    python uid_gate.py --limit 40
    python uid_gate.py --limit 40 --jitter 20 --null
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import vdb_index as vx                                      # noqa: E402
from vdb_fast import VdbSearcher                            # noqa: E402
from spfy4m import core                                     # noqa: E402

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
VIN, VDB, VCF = TOM / "tom.vin", TOM / "tom8.vdb", TOM / "tom.vcf"
SR = 8000

TEXT = ("Tonight, partly cloudy with a low near sixty two degrees. "
        "At eight fifteen p m, National Weather Service doppler radar "
        "indicated a line of severe thunderstorms capable of producing "
        "damaging winds.")

UNIT_RE = re.compile(
    r"\[unit\]\s+t=\s*([\d.]+)ms\s+file=\s*(\d+)\s+lp=\s*(\d+)\s+"
    r"dur=\s*(\d+)\s+n=\s*(\d+)\s+nom=\s*(\d+).*?cum=(\d+)")


def render_with_trace(text, out_wav):
    """-> (audio, [units]) where each unit carries its TRUE source."""
    env = dict(os.environ)
    env["SPFY_TRACE_UNITS"] = "1"
    r = subprocess.run([str(EXE), str(VIN), str(VDB), str(VCF), text,
                        str(out_wav)], capture_output=True, text=True,
                       env=env, check=False)
    units = []
    for line in (r.stdout + r.stderr).splitlines():
        m = UNIT_RE.search(line)
        if m:
            t, f, lp, dur, n, nom, cum = m.groups()
            units.append({"t_ms": float(t), "file": int(f), "lp": int(lp),
                          "dur_ms": int(dur), "n": int(n), "nom": int(nom),
                          "cum": int(cum)})
    x, sr = core.load_audio(out_wav, sr=SR)
    return x, units


def to_channel(src_wav, dst_wav, kbps=24, rate=16000):
    """The EXACT transform the direct corpus went through: 16 kHz mono
    24 kbps MP3, then back. Deterministic and re-runnable -- unlike off-air,
    which is why this gate is possible at all."""
    mp3 = Path(str(dst_wav) + ".mp3")
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(src_wav),
                    "-ac", "1", "-ar", str(rate), "-b:a", f"{kbps}k",
                    str(mp3)], check=False)
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3),
                    "-ac", "1", "-ar", str(SR), str(dst_wav)], check=False)
    return dst_wav


def cut(x, u, plen, jitter_ms=0, rng=None, mode="span"):
    """Unit audio from the render.

    `cum`/`n` are NOMINAL -- WSOLA moves the real joins, so this is already
    approximate for our OWN render. That drift is the alignment problem we
    face against S4, in miniature.

    mode='span'   : the whole unit from its nominal start (the naive cut).
    mode='center' : `plen` samples centred in the unit.

    ⚠ WHY CENTRED PROBES SHOULD WIN. Boundary error does not merely displace
    the window -- it CONTAMINATES the probe with the neighbouring unit's
    audio, so no amount of offset searching recovers it. A probe taken from
    the middle of the unit stays pure until the error exceeds half the
    unit's length, which converts a hard failure into a graceful one.
    """
    d = 0
    if jitter_ms and rng is not None:
        d = int(rng.normal(0, jitter_ms * SR / 1000.0))
    if mode == "center":
        mid = u["cum"] + u["n"] // 2 + d
        a, b = mid - plen // 2, mid + (plen - plen // 2)
    else:
        a, b = u["cum"] + d, u["cum"] + u["n"] + d
    a = max(0, min(a, len(x) - 1))
    b = max(a + 160, min(b, len(x)))
    return x[a:b].astype(np.float32)


def probe_set(units, x, searcher, jitter=0, seed=1, mode="span"):
    """-> (positions, nccs) for every unit, searched over the whole VDB.

    All probes must be the same length (`search` stacks them), so shorter
    ones are zero-padded. Padding perturbs NCC, which is one reason the
    centred mode -- where every probe is exactly `plen` -- is cleaner.
    """
    rng = np.random.default_rng(seed)
    probes = []
    for u in units:
        seg = cut(x, u, searcher.plen, jitter, rng, mode)
        seg = seg[:searcher.plen] if len(seg) > searcher.plen else seg
        if len(seg) < searcher.plen:
            seg = np.pad(seg, (0, searcher.plen - len(seg)))
        probes.append(seg)
    ncc, pos = searcher.search(probes, progress=False)
    return np.asarray(pos), np.asarray(ncc)


def sweep_point(units, x, searcher, ref_pos, jitter, mode, seeds=5, tol=160):
    """Agreement at one jitter level, averaged over several draws.

    ⚠ A single draw per level produced a NON-MONOTONIC curve (65.9% at 5 ms
    vs 67.0% at 10 ms) -- that was sampling noise being read as structure.
    Averaging over seeds and reporting the spread is what makes the curve
    quotable.
    """
    vals = []
    for s in range(seeds):
        pos, _ncc = probe_set(units, x, searcher, jitter=jitter,
                              seed=100 + s, mode=mode)
        vals.append(float(np.mean(np.abs(pos - ref_pos) <= tol)))
    return float(np.mean(vals)), float(np.std(vals))


def agree(ref_pos, pos, ncc, label, tol=160):
    """Fraction landing within `tol` samples (20 ms) of the clean answer.

    ⚠ THIS IS SELF-AGREEMENT, NOT ACCURACY. The clean-probe position is
    treated as truth because its NCC is ~1.0, not because it was verified
    against the VIN. Directly comparable to the ~55% figure measured on
    off-air audio ([[reference_instrument_selfagreement_55pct]]) -- that is
    the number this whole idea has to beat.
    """
    d = np.abs(pos - ref_pos)
    hit = float(np.mean(d <= tol))
    print(f"  {label:36s} agree={hit:6.1%}  "
          f"NCC med={np.median(ncc):.3f} p10={np.percentile(ncc, 10):.3f}  "
          f"median|dpos|={int(np.median(d))}")
    return hit


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--jitter", type=float, default=0.0,
                    help="ms of boundary error to simulate")
    ap.add_argument("--check-verify", action="store_true")
    ap.add_argument("--sweep", action="store_true",
                    help="alignment-precision sensitivity curve")
    ap.add_argument("--seeds", type=int, default=5,
                    help="draws per sweep point; 1 gives a noisy curve")
    a = ap.parse_args()

    if not EXE.exists():
        print(f"no build at {EXE}")
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="uidgate_"))
    clean_wav = tmp / "clean.wav"
    print("rendering with unit trace...")
    x_clean, units = render_with_trace(TEXT, clean_wav)
    print(f"  {len(units)} units traced, {len(x_clean)/SR:.2f}s rendered")
    if not units:
        print("  trace produced no units -- cannot proceed")
        return 1
    units = units[:a.limit]

    print("applying the real channel (16 kHz mono 24 kbps MP3)...")
    ch_wav = to_channel(clean_wav, tmp / "chan.wav")
    if not ch_wav.exists():
        print("  ffmpeg failed")
        return 1
    x_chan, _ = core.load_audio(ch_wav, sr=SR), None
    x_chan = x_chan[0] if isinstance(x_chan, tuple) else x_chan

    print("loading VDB...")
    entries, _meta = None, None
    searcher = VdbSearcher(str(VDB), verbose=False)
    entries = searcher.entries

    if a.check_verify:
        print("VdbSearcher.verify() -- probes cut FROM the haystack:")
        searcher.verify()

    print("\nreference pass: clean render, exact boundaries")
    ref_pos, ref_ncc = probe_set(units, x_clean, searcher)
    exact = float(np.mean(ref_ncc > 0.99))
    print(f"  {len(units)} probes, NCC median {np.median(ref_ncc):.3f}, "
          f"{exact:.0%} are near-exact VDB slices (NCC>0.99)")
    if exact < 0.5:
        print("  ⚠ most probes are NOT clean VDB slices -- WSOLA, crossfades")
        print("    and gain have altered them. The 'truth' below is then the")
        print("    instrument's own opinion, so read it as self-consistency.")

    print("\nSELF-AGREEMENT vs that reference (tol 20 ms)")
    agree(ref_pos, *probe_set(units, x_chan, searcher),
          label="MP3 24kbps, exact bounds")
    if a.jitter:
        agree(ref_pos, *probe_set(units, x_clean, searcher, jitter=a.jitter),
              label=f"clean, +/-{a.jitter:g}ms bounds")
        agree(ref_pos, *probe_set(units, x_chan, searcher, jitter=a.jitter),
              label=f"MP3 + /-{a.jitter:g}ms bounds  <- REALISTIC")

    if a.sweep:
        # THE DECIDING CURVE. The codec turned out to be nearly free, so the
        # only open question is how precise the alignment must be. Both probe
        # modes are swept side by side: 'span' is the naive cut, 'center'
        # avoids boundary contamination and should degrade far more slowly.
        # Each point is the mean of several seeds, with the spread shown --
        # single draws gave a non-monotonic curve that was pure noise.
        ref_c, _ = probe_set(units, x_clean, searcher, mode="center")
        print(f"\nALIGNMENT SENSITIVITY over MP3 "
              f"({a.seeds} seeds/point, +/- is 1 sd)")
        print(f"  {'bound err':>10s}  {'span-probe':>18s}  "
              f"{'centred-probe':>18s}")
        for j in (0.0, 2.0, 5.0, 10.0, 15.0, 20.0, 30.0, 50.0):
            ms, ss = sweep_point(units, x_chan, searcher, ref_pos, j,
                                 "span", a.seeds)
            mc, sc = sweep_point(units, x_chan, searcher, ref_c, j,
                                 "center", a.seeds)
            print(f"  +/-{j:5.1f} ms  {ms:11.1%} +/-{ss:4.1%}  "
                  f"{mc:11.1%} +/-{sc:4.1%}")
        print("  -> the alignment precision needed for a usable hit rate is")
        print("     the engineering target. The codec is not the problem.")

    # CHANCE FLOOR. Without it a number like 40% is unreadable.
    rng = np.random.default_rng(99)
    shuf = rng.permutation(ref_pos)
    print(f"\n  chance floor (shuffled pairing): "
          f"{float(np.mean(np.abs(shuf - ref_pos) <= 160)):.1%}")

    print("\nHOW TO READ THIS:")
    print("  * 'exact bounds' is an UPPER BOUND S4 can never afford -- there")
    print("    the boundaries come from alignment, not from our own trace.")
    print("  * the jittered MP3 row is the honest estimate.")
    print("  * beat ~55% (the off-air self-agreement) or the idea adds")
    print("    nothing over what already failed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
