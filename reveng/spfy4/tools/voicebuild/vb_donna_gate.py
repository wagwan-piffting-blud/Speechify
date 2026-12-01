#!/usr/bin/env python3
"""THE GATE for Donna: does the built voice sound like HER recordings?

`vb_gate.py` cannot be reused as-is. It anchors on vendor Jill rendering the
same text, which works when the target voice ships and can be rendered. Donna
does not ship -- her recordings ARE the only evidence of her -- so the
reference is the audio itself.

    CEILING  Donna's recordings against each other   within-speaker spread,
                                                     the best any build could do
    FLOOR    Donna's recordings vs JILL renders      a different speaker
    TEST     Donna's recordings vs DONNART renders   what we built

⚠ The ceiling is NOT zero and must be measured: her recordings span 22 offices
and several years, so her own pitch varies across them. Reading the test
without it would call normal variation a failure.

SPEED. This took over three minutes, for three avoidable reasons:

  1. It re-rendered every line on every run. Renders are now cached by
     (voice, text).
  2. It re-tracked every file on every run. F0 statistics are cached by
     (path, mtime, method, floor, ceiling).

⚠ It does NOT reuse the `.f0` sidecars, and that was tried and reverted.
`vb_f0.py` writes them with a per-corpus ESTIMATED range and zeroes anything
under `F0_MIN`, while the renders here are tracked at a fixed 60-400 Hz --
so her arm and the render arms would pass through different processing. It
looked like a free 20x speed-up and moved the test from 0.220 to 1.036 st,
which is the kind of "improvement" this project has learned to distrust.
Both arms go through the identical tracker, and caching supplies the speed.

    python vb_donna_gate.py --n 60
    python vb_donna_gate.py --n 60 --method harvest   # slow, for a check
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import wave
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, DATA, REPO, SCRATCH  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"
CACHE = Path(SCRATCH) / "vb_gate_cache"


def st_stats(hz):
    """(median semitone, IQR semitone) from an array of Hz, or None."""
    v = np.asarray(hz, dtype=np.float64)
    v = v[v > 0]
    if v.size < 40:
        return None
    st = 12.0 * np.log2(v / 100.0)
    return (float(np.median(st)),
            float(np.percentile(st, 75) - np.percentile(st, 25)))


def track_file(args):
    """F0 of a rendered wav. dio+stonemask by default -- ~10x harvest."""
    path, method = args
    import pyworld as pw
    if not os.path.isfile(path):
        return None
    with wave.open(str(path)) as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()),
                          dtype="<i2").astype(np.float64) / 32768.0
    if x.size < sr // 5:
        return None
    if method == "harvest":
        f0, _t = pw.harvest(x, sr, frame_period=5.0, f0_floor=60.0,
                            f0_ceil=400.0)
    else:
        f0, t = pw.dio(x, sr, frame_period=5.0, f0_floor=60.0, f0_ceil=400.0)
        f0 = pw.stonemask(x, f0, t, sr)
    return st_stats(f0)


def render(args):
    voice, text, out = args
    if os.path.isfile(out):
        return out
    d = L.VOICES[voice]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    p = subprocess.run(
        [str(SYNTH), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
         str(d / f"{voice}.vcf"), text, out],
        capture_output=True, text=True, env=env, timeout=300)
    return out if p.returncode == 0 and os.path.isfile(out) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60)
    # ⚠ Defaults reproduce the ORIGINAL measurement. Shortening the text or
    # switching tracker changes what is being compared, not just the cost.
    ap.add_argument("--chars", type=int, default=1200)
    ap.add_argument("--method", default="harvest", choices=("dio", "harvest"))
    ap.add_argument("--workers", type=int, default=min(20, os.cpu_count() or 4))
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args()

    adir = REPO / "reveng" / "en-US" / "donnart" / "output" / "audio"
    man = json.loads(
        (DATA / "vb_donna_manifest.json").read_text(encoding="utf-8"))
    stems = [m["stem"] for m in man
             if (adir / f"{m['stem']}.f0").is_file()
             and (adir / f"{m['stem']}.txt").is_file()]
    rnd = __import__("random").Random(31)
    stems = rnd.sample(stems, min(a.n, len(stems)))
    CACHE.mkdir(parents=True, exist_ok=True)
    print(f"{len(stems)} of her recordings  (method={a.method}, "
          f"{a.chars} chars/line)")

    texts = [(adir / f"{s}.txt").read_text(encoding="utf-8",
                                           errors="replace")[:a.chars]
             for s in stems]
    # ⚠ The VIN's mtime is part of the key. Without it a rebuild reuses the
    # PREVIOUS voice's renders and the gate silently scores the old build --
    # a cache that hides the thing it is meant to measure.
    stamp = {}
    for v in ("jill", "donnart"):
        p = L.VOICES[v] / f"{v}.vin"
        stamp[v] = f"{os.path.getmtime(p):.0f}" if p.is_file() else "0"
    jobs = []
    for v in ("jill", "donnart"):
        for i, t in enumerate(texts):
            h = hashlib.sha1(f"{v}|{stamp[v]}|{t}".encode("utf-8")
                             ).hexdigest()[:16]
            out = str(CACHE / f"{v}_{h}.wav")
            if a.no_cache and os.path.isfile(out):
                os.unlink(out)
            jobs.append((v, t, out))
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        list(ex.map(render, jobs))

    # ⚠ HER audio goes through the SAME tracker as the renders. Substituting
    # the .f0 sidecars here (different range, different floor) moved the test
    # from 0.220 to 1.036 st.
    paths = [str(adir / f"{s}.wav") for s in stems] + [j[2] for j in jobs]

    cpath = CACHE / "f0stats.json"
    cache = {}
    if cpath.is_file() and not a.no_cache:
        try:
            cache = json.loads(cpath.read_text(encoding="utf-8"))
        except ValueError:
            cache = {}

    def key(p):
        try:
            return f"{p}|{os.path.getmtime(p):.0f}|{a.method}"
        except OSError:
            return f"{p}|0|{a.method}"

    todo = [p for p in paths if key(p) not in cache]
    if todo:
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            for p, r in zip(todo, ex.map(track_file,
                                         [(p, a.method) for p in todo])):
                cache[key(p)] = r
        cpath.write_text(json.dumps(cache), encoding="utf-8")
    print(f"  tracked {len(todo)} new, {len(paths)-len(todo)} cached")

    got = [cache.get(key(p)) for p in paths]
    real = got[:len(stems)]
    got = got[len(stems):]
    arms = {"jill": got[:len(texts)], "donnart": got[len(texts):]}

    ok = [i for i, r in enumerate(real) if r]
    print(f"  usable: her recordings {len(ok)}/{len(stems)}, "
          + ", ".join(f"{v} {sum(1 for x in arms[v] if x)}" for v in arms))

    rr = [real[i] for i in ok]
    perm = list(range(len(rr)))
    rnd.shuffle(perm)
    cm = np.array([abs(rr[i][0] - rr[j][0])
                   for i, j in enumerate(perm) if i != j])
    cs = np.array([abs(rr[i][1] - rr[j][1])
                   for i, j in enumerate(perm) if i != j])
    print(f"\n  {'arm':<34s} {'n':>4s} {'|d median| st':>14s} "
          f"{'|d spread| st':>14s}")
    print(f"  {'CEILING  her recs vs her recs':<34s} {cm.size:4d} "
          f"{np.median(cm):14.3f} {np.median(cs):14.3f}")

    out = {}
    for v in ("jill", "donnart"):
        m = np.array([abs(real[i][0] - arms[v][i][0])
                      for i in ok if arms[v][i]])
        s = np.array([abs(real[i][1] - arms[v][i][1])
                      for i in ok if arms[v][i]])
        if not m.size:
            continue
        out[v] = (float(np.median(m)), float(np.median(s)))
        lbl = ("FLOOR    her recs vs jill" if v == "jill"
               else "TEST     her recs vs donnart")
        print(f"  {lbl:<34s} {m.size:4d} {np.median(m):14.3f} "
              f"{np.median(s):14.3f}")

    if "jill" in out and "donnart" in out:
        fm = out["jill"][0]
        tm = out["donnart"][0]
        cmed = float(np.median(cm))
        pos = (tm - cmed) / max(fm - cmed, 1e-9)
        print(f"\n  test sits {100*pos:.1f}% of the way from her own spread "
              f"({cmed:.3f}) to a different speaker ({fm:.3f})")
        if tm <= cmed * 1.25:
            print("  ✅ within her own recording-to-recording spread.")
        elif pos < 0.35:
            print("  ✅ much closer to her than to a different speaker.")
        elif pos < 0.7:
            print("  ⚠ closer to her than to Jill, but not decisively.")
        else:
            print("  ⛔ no better than a different speaker.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
