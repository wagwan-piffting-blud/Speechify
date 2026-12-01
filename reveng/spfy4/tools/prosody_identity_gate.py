"""GATE: prosody stage ON with zeroed params must be BYTE-IDENTICAL to OFF.

This is what keeps the byte-exact 1:1 audit safe while the stage exists.
Run it after ANY change to spfy/src/prosody/* or the synth hook.

Use SEVERAL phrases. The stage's first identity break was a rounding
coincidence that fired on roughly one unit in a thousand: radar, pangram and
a three-phrase render all stayed byte-identical while the svr phrase broke on
a single 42 ms unit with deltas up to 18k. A single-phrase gate reports
success on a stage that is corrupting audio.

    python prosody_identity_gate.py [--keep]

Exit 0 = all pass. Exit 1 = at least one phrase failed.
"""
import argparse
import hashlib
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
OUT = Path(r"/home/wags/ctmp/prosody_identity_gate")

PHRASES = {
    "radar": "This is a radar indicated threat.",
    "svr": ("The National Weather Service has issued a severe thunderstorm "
            "warning for the following counties."),
    "multi": ("This is a radar indicated threat. Take shelter now. "
              "Move to an interior room on the lowest floor."),
    "pangram": "The quick brown fox jumps over the lazy dog.",
    "flood": "Don't drown when encountering flooded roads.",
    "tropical": ("A tropical storm watch has been upgraded to a tropical "
                 "storm warning for the following areas."),
}

# Zeroing these must reduce the contour to a flat 0 st, i.e. exact identity.
ZEROED = {
    "SPFY_PROSODY_STAGE": "1",
    "SPFY_PROSODY_PM": str(TOM / "tom8"),
    "SPFY_PROSODY_ACCENT_ST": "0",
    "SPFY_PROSODY_DECL_ST": "0",
    "SPFY_PROSODY_FALL_ST": "0",
    "SPFY_PROSODY_BASE_HZ": "0",
}
ON = {
    "SPFY_PROSODY_STAGE": "1",
    "SPFY_PROSODY_PM": str(TOM / "tom8"),
}


def render(text, out, extra):
    """Render with a clean SPFY_PROSODY_* environment plus `extra`."""
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_PROSODY")]:
        env.pop(k, None)
    env.update(extra)
    r = subprocess.run([str(EXE), str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                        str(TOM / "tom.vcf"), text, str(out)],
                       capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise SystemExit(f"synth failed ({r.returncode}):\n{r.stderr}")
    return hashlib.sha256(Path(out).read_bytes()).hexdigest()


def pcm(p):
    with wave.open(str(p), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def report_diff(a_path, b_path):
    """Localise a failure — a diffuse difference and a single mangled unit
    have completely different causes."""
    a, b = pcm(a_path), pcm(b_path)
    if len(a) != len(b):
        print(f"    LENGTH differs: {len(a)} vs {len(b)}")
        return
    d = a.astype(np.int32) - b.astype(np.int32)
    nz = np.nonzero(d)[0]
    print(f"    {nz.size}/{len(a)} samples differ ({100.0*nz.size/len(a):.3f}%),"
          f" max |delta| {np.abs(d).max()}")
    if nz.size:
        brk = np.nonzero(np.diff(nz) > 1)[0]
        starts = np.concatenate([[nz[0]], nz[brk + 1]])
        ends = np.concatenate([nz[brk], [nz[-1]]])
        span = (nz[-1] - nz[0]) / 8000.0
        print(f"    {len(starts)} region(s) spanning {nz[0]/8000.0:.3f}"
              f"..{nz[-1]/8000.0:.3f} s ({span:.3f} s)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true",
                    help="keep the rendered WAVs for inspection")
    args = ap.parse_args()

    if not EXE.exists():
        raise SystemExit(f"no synth binary at {EXE}")
    OUT.mkdir(parents=True, exist_ok=True)

    fail = 0
    for slug, text in PHRASES.items():
        off_p, zer_p, on_p = (OUT / f"{slug}_{k}.wav"
                              for k in ("off", "zeroed", "on"))
        off = render(text, off_p, {})
        zer = render(text, zer_p, ZEROED)
        on = render(text, on_p, ON)

        identical = off == zer
        active = on != off
        print(f"{slug:9s} zeroed==off: {'PASS' if identical else 'FAIL'}"
              f"   stage active: {'yes' if active else 'NO — stage is inert!'}")
        if not identical:
            fail += 1
            report_diff(off_p, zer_p)
        if not active:
            fail += 1

        if not args.keep:
            for p in (off_p, zer_p, on_p):
                p.unlink(missing_ok=True)

    print()
    if fail:
        print(f"{fail} FAILURE(S) — the 1:1 audit is NOT safe with the stage "
              f"compiled in")
    else:
        print(f"ALL PASS ({len(PHRASES)} phrases)")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
