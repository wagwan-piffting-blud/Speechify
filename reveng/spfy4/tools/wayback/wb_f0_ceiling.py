#!/usr/bin/env python3
"""The F0 instrument CEILING, measured on Tom against a KNOWN-TRUE match.

Every previous prosody comparison in this project compared our render of one
set of texts against real audio of a DIFFERENT set, so "residual differences
are partly text" was baked in and unremovable. The hand review plus
`wb_text_verify.py` now yield pairs where the text IS the speech in the
recording -- verified by a duration gate that 109 of 112 wrong products fail
outright.

That makes this possible: render OUR Tom on the verified text and compare F0 to
the REAL Tom recording of those exact words. Tom is the one voice where we hold
the genuine SpeechWorks original, so the pair is a true match and whatever gap
appears is the FLOOR -- the irreducible noise of codec, channel, segmentation
slop and cue error, not a voice difference.

⭐ WITHOUT THIS NUMBER NO MARA RESULT CAN BE READ. If matched Tom-vs-Tom already
sits 0.4 st apart, a 0.5 st Mara gap means almost nothing; if Tom lands at 0.05,
0.5 is real. Reading a comparison against a ceiling that was never measured is
what cost this project its earlier conclusions.

⚠ BOTH ARMS PASS THROUGH THE SAME CHAIN. The reference is an mp3 off a web
server; our render is 8 kHz PCM. Comparing them raw would measure the codec.
Our audio is therefore encoded to mp3 with the same settings and decoded back
before analysis, so the only asymmetry left is the one under test.

    python wb_f0_ceiling.py --limit 20
    python wb_f0_ceiling.py
"""
import argparse
import concurrent.futures as cf
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import DATA, REPO, SCRATCH, SYNTH_EXE, ensure   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

PAIRS = DATA / "wayback_verified_pairs.json"
WORK = SCRATCH / "f0_ceiling"
VOICE = REPO / "en-US" / "tom"
SR = 16000


def decode(path, dst):
    """Any input -> 16 kHz mono wav, one code path for both arms."""
    if dst.is_file():
        return dst
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path),
         "-ac", "1", "-ar", str(SR), "-y", str(dst)],
        capture_output=True, text=True, timeout=180)
    return dst if dst.is_file() and r.returncode == 0 else None


def render_and_match_chain(text, stem, voice="tom", prefix=None):
    """Render our Tom, then push it through the SAME mp3 chain as the reference.

    The encode is not cosmetic. F0 estimation is fairly robust to mp3, but
    "fairly" is not "measurably zero", and an asymmetric chain between arms is
    exactly the mistake that produced a confident wrong headline earlier in
    this project.
    """
    prefix = prefix or voice
    vdir = REPO / "en-US" / voice
    txt = WORK / f"{stem}.in.txt"
    raw = WORK / f"{stem}.{voice}.wav"
    mp3 = WORK / f"{stem}.{voice}.mp3"
    out = WORK / f"{stem}.{voice}16.wav"
    if out.is_file():
        return out
    txt.write_text(text[:6000], encoding="latin-1")
    subprocess.run(
        [str(SYNTH_EXE), str(vdir / f"{prefix}.vin"),
         str(vdir / f"{prefix}8.vdb"), str(vdir / f"{prefix}.vcf"),
         "-f", str(txt), str(raw)],
        capture_output=True, text=True, timeout=600)
    if not raw.is_file():
        return None
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(raw),
         "-ac", "1", "-ar", "22050", "-b:a", "32k", "-y", str(mp3)],
        capture_output=True, text=True, timeout=180)
    if not mp3.is_file():
        return None
    return decode(mp3, out)


def f0_frames(wav):
    """Voiced F0 frames in Hz. praat via parselmouth, pyworld as fallback."""
    try:
        import parselmouth
        snd = parselmouth.Sound(str(wav))
        p = snd.to_pitch(time_step=0.01, pitch_floor=60.0, pitch_ceiling=400.0)
        v = p.selected_array["frequency"]
        return v[v > 0]
    except Exception:                                    # noqa: BLE001
        pass
    try:
        import pyworld
        import soundfile as sf
        x, sr = sf.read(str(wav))
        x = np.asarray(x, dtype=np.float64)
        f0, t = pyworld.dio(x, sr, frame_period=10.0)
        f0 = pyworld.stonemask(x, f0, t, sr)
        return f0[f0 > 0]
    except Exception:                                    # noqa: BLE001
        return np.array([])


def stats(v):
    if v.size < 30:
        return None
    q1, q3 = np.percentile(v, [25, 75])
    if q1 <= 0:
        return None
    return float(np.median(v)), float(12.0 * np.log2(q3 / q1))


def one(job):
    g, arms = job
    stem = g["digest"][:16]
    ref16 = decode(Path(g["audio"]), WORK / f"{stem}.ref16.wav")
    if not ref16:
        return None
    a = stats(f0_frames(ref16))
    if not a:
        return None
    row = {"stem": g["stem"], "office": g["office"],
           "ref_med": a[0], "ref_spread": a[1],
           "dur_err": g.get("dur_err"), "agreement": g.get("agreement")}
    for voice, prefix in arms:
        w = render_and_match_chain(g["text"], stem, voice, prefix)
        b = stats(f0_frames(w)) if w else None
        if not b:
            return None
        row[voice] = {"med": b[0], "spread": b[1],
                      "d_med_st": 12.0 * np.log2(b[0] / a[0]),
                      "d_spread_st": b[1] - a[1]}
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--speaker", default="tom",
                    help="which verified pairs to measure")
    ap.add_argument("--arms", default="tom",
                    help="comma-separated voice dirs to render and compare")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    if not PAIRS.is_file():
        print(f"missing {PAIRS}; run wb_text_verify.py first", file=sys.stderr)
        return 1
    pairs = [g for g in json.loads(PAIRS.read_text(encoding="utf-8"))
             if g.get("speaker") == a.speaker]
    if a.limit:
        pairs = pairs[:a.limit]
    arms = [(v.strip(), None) for v in a.arms.split(",") if v.strip()]
    ensure(WORK)
    print(f"{len(pairs)} verified {a.speaker} pairs   arms: "
          + ", ".join(v for v, _ in arms))
    if not SYNTH_EXE.is_file():
        print(f"missing {SYNTH_EXE}", file=sys.stderr)
        return 1

    with cf.ThreadPoolExecutor(a.workers) as ex:
        rows = [r for r in ex.map(one, ((g, arms) for g in pairs)) if r]
    if not rows:
        print("nothing measured", file=sys.stderr)
        return 1

    print(f"\nmeasured {len(rows)} of {len(pairs)}")
    print(f"\n  {'arm':22s} {'median F0':>10s} {'spread':>8s}")
    print(f"  {'REAL ' + a.speaker:22s} "
          f"{np.median([r['ref_med'] for r in rows]):9.1f}  "
          f"{np.median([r['ref_spread'] for r in rows]):7.2f}")
    for voice, _p in arms:
        print(f"  {voice:22s} "
              f"{np.median([r[voice]['med'] for r in rows]):9.1f}  "
              f"{np.median([r[voice]['spread'] for r in rows]):7.2f}")

    print(f"\nPER-PAIR DIFFERENCE from real {a.speaker}, matched text")
    print(f"  {'arm':22s} {'|dF0| med':>10s} {'p90':>7s} "
          f"{'signed':>8s} {'|dspread|':>10s}")
    for voice, _p in arms:
        dm = np.abs([r[voice]["d_med_st"] for r in rows])
        sg = np.array([r[voice]["d_med_st"] for r in rows])
        dsp = np.abs([r[voice]["d_spread_st"] for r in rows])
        print(f"  {voice:22s} {np.median(dm):9.3f}  "
              f"{np.percentile(dm, 90):6.3f}  {sg.mean():+7.3f}  "
              f"{np.median(dsp):9.3f}")

    out = Path(a.out) if a.out else DATA / f"wayback_f0_{a.speaker}.json"
    out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
