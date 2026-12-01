#!/usr/bin/env python3
"""Cut the SAME word span out of two arms' renders, for a pinpoint A/B.

When two arms differ on one long line, "listen to both files" wastes the
listener's time and invites the wrong word being blamed — I have already
chased a defect to the wrong slot once this session by reasoning about the
trace instead of hearing it. `SPFY_WORD_EVENTS_FILE` gives the sample offset
of every word, so the disputed span can be handed over on its own, from each
arm, aligned.

    py vb_wordclip.py --voices crsmara2,crsmara2pf --line 3 \\
        --from 10 --to 16 --out /home/wags/ctmp/clip
"""
import argparse
import os
import subprocess
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import SCRATCH, SYNTH_EXE  # noqa: E402
import vb_listen as L                 # noqa: E402
from vb_joinpath import held_out      # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def render(voice, text, wav, wev, extra=None):
    d = L.VOICES[voice]
    cmd = [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
           str(d / f"{voice}.vcf"), text, str(wav)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    # An arm can differ by an ENGINE SWITCH rather than by voice -- e.g.
    # SPFY_NO_PSA=1 to take the anchor path out and hear what the plain
    # per-half-phone DP would have produced at the same slots.
    for k, v in (extra or {}).items():
        env[k] = v
    subprocess.run(cmd, capture_output=True, env=env, timeout=1800)
    return os.path.isfile(wav)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", required=True)
    ap.add_argument("--line", type=int, default=None,
                    help="index into the held-out ASR corpus (1-based)")
    ap.add_argument("--text", default=None)
    ap.add_argument("--from", dest="w0", type=int, default=0)
    ap.add_argument("--to", dest="w1", type=int, default=999)
    ap.add_argument("--pad-ms", type=int, default=120)
    ap.add_argument("--out", default=str(SCRATCH / "vb_wordclip"))
    ap.add_argument("--arm", action="append", default=[],
                    help="an extra arm as NAME:KEY=VAL[,KEY=VAL]; renders the "
                         "FIRST --voices voice with those engine env vars set. "
                         "e.g. --arm noanchor:SPFY_NO_PSA=1")
    a = ap.parse_args()

    text = a.text or held_out(60)[a.line - 1]
    words = text.split()
    os.makedirs(a.out, exist_ok=True)
    print(f"line: {text}")
    # ⚠ INDICES ARE WORD EVENTS, NOT RAW-TEXT WORDS. The FE expands, so `MPH`
    # becomes three words and every later index shifts — 15 raw words produced
    # 19 events here, and clipping by raw position cut the wrong span.
    print(f"raw words: {len(words)}   (indices below are WORD EVENTS, "
          f"post-FE — expansions like MPH -> 'miles per hour' shift them)\n")
    lo, hi = a.w0, a.w1

    arms = [(v.strip(), v.strip(), None)
            for v in a.voices.split(",") if v.strip()]
    base_voice = arms[0][1] if arms else None
    for spec in a.arm:
        name, _, kvs = spec.partition(":")
        env = dict(kv.split("=", 1) for kv in kvs.split(",") if "=" in kv)
        arms.append((name.strip(), base_voice, env))

    for label, v, env in arms:
        wav = os.path.join(a.out, f"_full_{label}.wav")
        wev = os.path.join(a.out, f"_full_{label}.wev")
        if not render(v, text, wav, wev, env):
            print(f"  {label}: render failed")
            continue
        if env:
            print(f"  ({label} = voice {v} with "
                  + " ".join(f"{k}={x}" for k, x in env.items()) + ")")
        ev = [int(l.split("\t")[0]) for l in
              open(wev, encoding="utf-8").read().splitlines() if "\t" in l]
        with wave.open(wav) as w:
            sr, nch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        if not ev:
            print(f"  {label}: no word events")
            continue
        hi_v = min(hi, len(ev) - 1)
        pad = int(a.pad_ms * sr / 1000)
        s0 = max(0, (ev[lo] if lo < len(ev) else ev[-1]) - pad)
        s1 = min(len(x), (ev[hi_v + 1] if hi_v + 1 < len(ev) else len(x)) + pad)
        out = os.path.join(a.out, f"{label}_w{lo}-{hi}.wav")
        with wave.open(out, "wb") as w:
            w.setnchannels(nch)
            w.setsampwidth(sw)
            w.setframerate(sr)
            w.writeframes(x[s0:s1].tobytes())
        print(f"  {label}: {len(ev)} word events, clip "
              f"{(s1 - s0) / sr:.2f}s -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
