#!/usr/bin/env python3
"""Level of each contiguous RUN against the rest of its own utterance.

⚠ THIS IS THE STATISTIC THE OTHER TWO MISS, and a heard defect proved it.
`vb_level` compares whole recordings across the corpus and found our spread
identical to jill's. `vb_joinlevel` compares 20 ms either side of a seam and
found our step slightly smaller than hers. Both can be clean while one WORD of
an utterance sits 6 dB below its neighbours: the level walks in over a couple
of joins, so no single seam steps much, and the recordings involved are each
individually normal.

What a listener hears is a span of output that is quieter than the span around
it. So measure spans, in the rendered output, relative to that output's own
speech level -- and give every number jill's value beside it, because
concatenation is never perfectly level and without her there is no scale.

    python vb_runlevel.py --text "..."          one utterance, run by run
    python vb_runlevel.py --n 30                corpus-wide, ours vs jill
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, DATA  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_listen as L  # noqa: E402
from vb_addrcheck import read_indx  # noqa: E402

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"
FR = 80          # 10 ms at 8 kHz


def corpus_lines(n):
    rows = json.loads((DATA / "vb_corpus.json").read_text("utf-8"))["rows"]
    sel = set(json.loads((DATA / "vb_selection.json").read_text("utf-8"))["ids"])
    held = [x for x in rows if x["source"] == "existing" and x["id"] not in sel
            and 6 <= len(x["text"].split()) <= 22]
    import random
    return [x["text"] for x in random.Random(4242).sample(held, n)]


def resolve(voice):
    """(directory, stem) from a registry name OR a build directory.

    The arms that matter now live in /home/wags/ctmp/crsmara_* and are not in the
    registry; hardcoding registry names also left `donnart` in the comparison
    list long after that voice was gone, which is a KeyError, not a result.
    """
    d = L.VOICES.get(voice)
    if d is not None:
        return Path(d), voice
    p = Path(voice)
    vins = sorted(p.glob("*.vin"))
    if len(vins) != 1:
        raise SystemExit(f"{voice}: expected one .vin, found {len(vins)}")
    return p, vins[0].stem


def label_of(voice):
    return voice if L.VOICES.get(voice) else Path(voice).name


def names_of(voice):
    d, stem = resolve(voice)
    vdb = V.Riff(V.read_encoded(d / f"{stem}8.vdb"))
    return [nm for _o, nm in read_indx(vdb)[:-1]]


def units_of(voice):
    d, stem = resolve(voice)
    vin = V.Riff(V.read_encoded(d / f"{stem}.vin"))
    ver, udata = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(udata) // stride
    raw = np.frombuffer(udata, dtype=np.uint8,
                        count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    return (raw[:, off["file_idx"]].astype(np.int64)
            | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8))


def render(voice, text, keep_wav=None):
    d, stem = resolve(voice)
    fd, dp = tempfile.mkstemp(suffix=".jsonl")
    os.close(fd)
    wav = keep_wav or os.path.join(tempfile.gettempdir(),
                                   f"rl_{label_of(voice)}.wav")
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_UID_DUMP"] = dp
    r = subprocess.run([str(SYNTH), str(d / f"{stem}.vin"),
                        str(d / f"{stem}8.vdb"), str(d / f"{stem}.vcf"),
                        text, wav], capture_output=True, text=True, env=env,
                       timeout=300)
    runs = []
    if r.returncode == 0:
        with open(dp, "r", encoding="utf-8", errors="replace") as f:
            for ln in f:
                if '"emit"' not in ln:
                    continue
                try:
                    j = json.loads(ln)
                except ValueError:
                    continue
                if j.get("k") == 0:
                    runs.append((int(j["out"]), int(j["uid"]),
                                 int(j.get("run", 1))))
    os.unlink(dp)
    if not os.path.isfile(wav):
        return None, []
    with wave.open(wav, "rb") as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()),
                            dtype="<i2").astype(np.float64)
    return pcm, sorted(set(runs))


def run_levels(pcm, runs):
    """(start, end, dB) per run, and the utterance's own speech level."""
    nf = len(pcm) // FR
    fr = pcm[:nf * FR].reshape(nf, FR)
    rms = np.sqrt((fr * fr).mean(axis=1) + 1e-9)
    db = 20.0 * np.log10(rms / 32768.0 + 1e-12)
    hi = np.percentile(db, 95)
    ref = float(np.median(db[db > hi - 25.0]))
    out = []
    for k, (s, uid, n) in enumerate(runs):
        e = runs[k + 1][0] if k + 1 < len(runs) else len(pcm)
        f0, f1 = s // FR, min(e // FR, nf)
        if f1 - f0 < 2:
            continue
        seg = db[f0:f1]
        sp = seg[seg > hi - 25.0]
        if sp.size < 2:
            continue
        out.append((s, e, float(np.median(sp)), uid, n))
    return out, ref


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default=None)
    ap.add_argument("--voice", default="donnasfix")
    ap.add_argument("--ref", default="jill",
                    help="the scale. Concatenation is never perfectly level, "
                         "so a number without hers means nothing")
    ap.add_argument("--also", action="append", default=[])
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--line", type=int, default=None,
                    help="1-based index into the held-out corpus lines")
    a = ap.parse_args()

    if a.text or a.line:
        text = a.text or corpus_lines(60)[a.line - 1]
        nm = names_of(a.voice)
        fi = units_of(a.voice)
        pcm, runs = render(a.voice, text)
        lv, ref = run_levels(pcm, runs)
        print(f"{a.voice}: {text!r}")
        print(f"utterance speech level {ref:.1f} dBFS, {len(lv)} runs\n")
        print(f"{'t(ms)':>7s} {'dB':>7s} {'vs utt':>7s} {'run':>4s}  recording")
        for s, _e, d, uid, n in lv:
            f = int(fi[uid]) if uid < len(fi) else -1
            src = nm[f] if 0 <= f < len(nm) else f"?{f}"
            flag = "  <<< QUIET" if d - ref < -4 else ""
            print(f"{s / 8:7.0f} {d:7.1f} {d - ref:+7.1f} {n:4d}  {src}{flag}")
        arr = np.array([d - ref for _s, _e, d, _u, _n in lv])
        print(f"\nspread of run levels within this utterance: "
              f"sd {arr.std():.1f} dB, min {arr.min():+.1f}, "
              f"max {arr.max():+.1f}")
        return 0

    print(f"run level vs the utterance's own level, {a.n} lines\n")
    print(f"{'voice':<11s} {'runs':>6s} {'sd':>6s} {'p10':>7s} "
          f"{'<-4dB':>7s} {'<-6dB':>7s}")
    for v in [a.ref] + [a.voice] + list(a.also):
        allv = []
        for t in corpus_lines(a.n):
            pcm, runs = render(v, t)
            if pcm is None:
                continue
            lv, ref = run_levels(pcm, runs)
            allv += [d - ref for _s, _e, d, _u, _n in lv]
        if not allv:
            continue
        s = np.array(allv)
        print(f"{v:<11s} {s.size:6d} {s.std():6.2f} "
              f"{np.percentile(s, 10):7.2f} {np.mean(s < -4):7.1%} "
              f"{np.mean(s < -6):7.1%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
