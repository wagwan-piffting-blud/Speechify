#!/usr/bin/env python3
"""Spectral discontinuity AT the joins, against a matched mid-unit control.

`vb_specjump.py` measured spectral change over every frame pair and could not
separate the voices, because the tail is dominated by NATURAL phone
transitions -- a /t/ burst is a huge spectral jump with no join near it. This
looks only where the joins are.

⭐⭐ THE CONTROL CAN FAIL, WHICH IS THE POINT. Two populations through the
identical instrument:

    JOIN      the frame pair straddling a unit boundary the engine SPLICED
              (not a same-rec continuation)
    CONTROL   frame pairs the same distance apart, taken MID-UNIT, from the
              same renders

If JOIN and CONTROL score the same, there is no splice artefact to find and
this instrument says so. A ratio near 1.0 is a real negative, not a null
result. `same_rec` boundaries are a THIRD population and belong with the
control -- they are continuous audio and the engine charges 0 for them.

Positions come from `SPFY_TRACE_UNITS`, whose `[unit]` line carries uid, run
and a cumulative sample count (uid/run added 2026-08-15 for exactly this).
⚠ `cum` advances by `nominal_n`, the pre-WSOLA length, so a position is
accurate to within one WSOLA lag; frames are taken with a guard band either
side rather than exactly on the boundary.

    py vb_joinspec2.py --voices jill,tom,crsmara2s --n 20
"""
import argparse
import os
import re
import statistics
import subprocess
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH, SYNTH_EXE   # noqa: E402
import vb_listen as L                        # noqa: E402
from vb_joinpath import held_out             # noqa: E402
from vb_pathjoins import Voice               # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SR = 8000
WIN = 160
NB = 20
RE_UNIT = re.compile(r"\[unit\]\s+t=\s*([\d.]+)ms\s+uid=\s*(\d+)\s+run=\s*"
                     r"(\d+).*?cum=(\d+)")


def read8k(path):
    with wave.open(path) as w:
        sr, nch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    if nch > 1:
        x = x[::nch]
    x = x.astype(np.float64) / 32768.0
    if sr != SR:
        n = int(round(len(x) * SR / sr))
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return x


def frame(x, c):
    """mean-removed log band energies for the frame centred at sample c."""
    a = int(c) - WIN // 2
    if a < 0 or a + WIN > len(x):
        return None
    seg = x[a:a + WIN] * np.hanning(WIN)
    sp = np.abs(np.fft.rfft(seg)) ** 2
    e = np.linspace(0, WIN // 2, NB + 1).astype(int)
    b = np.array([np.log(sp[e[i]:max(e[i + 1], e[i] + 1)].sum() + 1e-12)
                  for i in range(NB)])
    if b.sum() < -200:
        return None
    return b - b.mean()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,tom,crsmara2s")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--guard", type=int, default=120,
                    help="samples either side of the boundary (15 ms), to "
                         "clear the WSOLA lag")
    ap.add_argument("--out", default=str(SCRATCH / "vb_joinspec2"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    p = DATA / "vb_final_probe.txt"
    sets = [("weather (in-domain)", held_out(a.n))]
    if p.is_file():
        sets.append(("general (OUT of domain)",
                     [l.strip() for l in open(p, encoding="utf-8")
                      if l.strip()][:a.n]))

    for label, texts in sets:
        print(f"\n{label}: {len(texts)} texts")
        print(f"  {'voice':<12s} {'joins':>7s} {'JOIN med':>9s} "
              f"{'CTRL med':>9s} {'ratio':>7s} {'JOIN p90':>9s}")
        print("  " + "-" * 60)
        for v in [s.strip() for s in a.voices.split(",") if s.strip()]:
            try:
                vo = Voice(v)
            except KeyError:
                continue
            d = L.VOICES[v]
            jd, cd = [], []
            for i, t in enumerate(texts):
                wav = os.path.join(a.out, f"{v}_{len(label)}_{i}.wav")
                env = {k: x for k, x in os.environ.items()
                       if not k.startswith("SPFY_")}
                env["SPFY_TRACE_UNITS"] = "1"
                pr = subprocess.run(
                    [str(SYNTH_EXE), str(d / f"{v}.vin"),
                     str(d / f"{v}8.vdb"), str(d / f"{v}.vcf"), t, wav],
                    capture_output=True, env=env, timeout=900)
                rows = [(int(m.group(2)), int(m.group(4))) for m in
                        RE_UNIT.finditer(pr.stderr.decode("utf-8", "replace"))]
                if len(rows) < 3 or not os.path.isfile(wav):
                    continue
                x = read8k(wav)
                for k in range(1, len(rows)):
                    pu, cu = rows[k - 1][0], rows[k][0]
                    cum = rows[k][1]
                    # continuous audio -> belongs with the control
                    if vo.classify(pu, cu) == "same_rec":
                        continue
                    f0 = frame(x, cum - a.guard)
                    f1 = frame(x, cum + a.guard)
                    if f0 is not None and f1 is not None:
                        jd.append(float(np.linalg.norm(f1 - f0)))
                # matched control: same spacing, taken mid-unit
                for k in range(1, len(rows)):
                    mid = (rows[k - 1][1] + rows[k][1]) // 2
                    f0 = frame(x, mid - a.guard)
                    f1 = frame(x, mid + a.guard)
                    if f0 is not None and f1 is not None:
                        cd.append(float(np.linalg.norm(f1 - f0)))
            if len(jd) < 20 or len(cd) < 20:
                print(f"  {v:<12s} (too few: {len(jd)} joins, {len(cd)} ctrl)")
                continue
            jm, cm = statistics.median(jd), statistics.median(cd)
            p90 = sorted(jd)[int(0.90 * len(jd))]
            print(f"  {v:<12s} {len(jd):>7,d} {jm:>9.3f} {cm:>9.3f} "
                  f"{jm / cm:>7.2f} {p90:>9.3f}")
        print("  ratio ~1.0 = the splices are indistinguishable from mid-unit "
              "audio,\n  which is a REAL NEGATIVE. >1 = the joins are visibly "
              "worse.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
