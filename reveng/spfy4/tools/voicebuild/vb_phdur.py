#!/usr/bin/env python3
"""Realised duration of a named phone, per arm, on identical text.

Before spending the expensive path on new material, establish that the
material DELIVERS what it is being generated for. "international" fails
because its phrase-final syllabic /l/ is 60 ms; generating 1,773 sentences is
only worth doing if the reference voice actually renders a long one in the
same position.

⭐ THE CEILING AND THE ARM GO THROUGH IDENTICAL PROCESSING. Both voices render
the SAME texts through the SAME engine, and the duration is read from the
engine's own chosen path (`SPFY_DUMP_PATH` uid per half-phone) against each
voice's own unit table -- not from an aligner, not from a file size. The
engine plays segmentation verbatim (engine fact 1), so the sum of `dur_like`
over the chosen units IS the realised duration.

⚠ POSITION IS PART OF THE QUESTION. `--where last` takes the final occurrence
of the phone, which for these frames is the phrase-final one; `--where all`
pools every occurrence and will mix a starved position with a healthy one.
Measured on crsmara2 the `el` pool is 14 mid-sentence and 2 phrase-final, so
pooling hides the entire defect.

    py vb_phdur.py --voices jill,crsmara2 --phone el --where last \\
        --from-json ../../data/vb_gap_words_final_phrases.json --n 30
"""
import argparse
import json
import os
import statistics
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import SCRATCH, SYNTH_EXE   # noqa: E402
import vb_vin as V                     # noqa: E402
import vb_listen as L                  # noqa: E402
from vb_slotcands import hp_phones, RE_HP   # noqa: E402
import subprocess                      # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def durations(voice):
    d = L.VOICES[voice]
    riff = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    ver, ud = V.unit_version(riff)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    return (raw[:, off["dur_like"]].astype(np.int64)
            | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))


def render(voice, text, wav):
    d = L.VOICES[voice]
    cmd = [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
           str(d / f"{voice}.vcf"), text, str(wav)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_DUMP_PATH"] = "1"
    env["SPFY_PSA_DEBUG"] = "1"
    p = subprocess.run(cmd, capture_output=True, env=env, timeout=1800)
    return (p.stdout.decode("utf-8", "replace"),
            p.stderr.decode("utf-8", "replace"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,crsmara2")
    ap.add_argument("--phone", default="el")
    ap.add_argument("--where", choices=("last", "first", "all"),
                    default="last")
    ap.add_argument("--from-json", default=None)
    ap.add_argument("--texts", default=None, help="file, one per line")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--out", default=str(SCRATCH / "vb_phdur"))
    a = ap.parse_args()

    if a.from_json:
        rows = json.loads(open(a.from_json, encoding="utf-8").read())["rows"]
        texts = [r["text"] for r in rows][:a.n]
    elif a.texts:
        texts = [l.strip() for l in open(a.texts, encoding="utf-8")
                 if l.strip()][:a.n]
    else:
        print("pass --from-json or --texts")
        return 2
    os.makedirs(a.out, exist_ok=True)
    voices = [v.strip() for v in a.voices.split(",") if v.strip()]
    print(f"{len(texts)} texts   phone {a.phone!r}   position {a.where}\n")

    dur = {v: durations(v) for v in voices}
    res = {v: [] for v in voices}
    for i, t in enumerate(texts):
        for v in voices:
            sout, serr = render(v, t, os.path.join(a.out, f"{v}_{i}.wav"))
            ph = hp_phones(serr)
            uids = {}
            for line in sout.splitlines():
                m = RE_HP.match(line)
                if m:
                    uids.setdefault(int(m.group(1)), int(m.group(2)))
            hits = sorted(h for h, nm in ph.items()
                          if nm.startswith(a.phone + "."))
            if not hits:
                continue
            # A phone occupies two consecutive half-phones; group them.
            groups, cur = [], [hits[0]]
            for h in hits[1:]:
                if h == cur[-1] + 1:
                    cur.append(h)
                else:
                    groups.append(cur)
                    cur = [h]
            groups.append(cur)
            pick = ({"last": groups[-1:], "first": groups[:1],
                     "all": groups})[a.where]
            for g in pick:
                ms = 0
                ok = True
                for h in g:
                    u = uids.get(h)
                    if u is None or u >= len(dur[v]):
                        ok = False
                        break
                    ms += int(dur[v][u])
                if ok:
                    res[v].append(ms)
        if (i + 1) % 10 == 0:
            print(f"  {i + 1}/{len(texts)} texts", flush=True)

    print()
    hdr = (f"  {'voice':<12s} {'n':>5s} {'median':>8s} {'mean':>8s} "
           f"{'p10':>7s} {'p90':>7s} {'min':>6s} {'max':>6s}")
    print(hdr)
    print("  " + "-" * (len(hdr) - 2))
    for v in voices:
        xs = sorted(res[v])
        if not xs:
            print(f"  {v:<12s} (no measurement)")
            continue
        def pct(p):
            return xs[min(len(xs) - 1, int(p * len(xs)))]
        print(f"  {v:<12s} {len(xs):>5d} {statistics.median(xs):>8.1f} "
              f"{statistics.mean(xs):>8.1f} {pct(0.10):>7d} {pct(0.90):>7d} "
              f"{xs[0]:>6d} {xs[-1]:>6d}")
    if len(voices) == 2 and all(res[v] for v in voices):
        ref, arm = voices
        r = statistics.median(res[arm]) / statistics.median(res[ref])
        print(f"\n  {arm} realises {r:.2f}x the {ref} median in this "
              f"position.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
