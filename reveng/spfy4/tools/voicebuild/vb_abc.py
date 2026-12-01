#!/usr/bin/env python3
"""Lay N builds side by side in one folder, for judging by ear.

The numbers are a proxy and this corpus has already produced a case where every
structural metric improved and the voice got worse. So every candidate build
ships with audio, on the SAME lines the measurement used, arranged so the
comparison is easy to actually make:

    lines/NN_<voice>.wav    every render on its own
    pairs/NN_abc.wav        one line, every build back to back  <- the A/B
    reel_<voice>.wav        one build end to end                <- for flow
    reel_abc.wav            everything, interleaved
    MANIFEST.txt            index -> text, and the playback order

⚠ THE ORDER IS FIXED AND WRITTEN DOWN, NOT SHUFFLED. Knowing which is which is
the point here -- this is a diagnostic, not a blind test. If a blind comparison
is wanted, that is a different tool and it has to record the key somewhere the
listener does not see.

⚠ THE LINES ARE THE MEASUREMENT'S LINES. Same corpus rows, same filter, same
Random(4242) as vb_asrcheck, so line 31 here is line 31 in the WER table and a
disagreement can be chased to a specific utterance instead of a general
impression.

    python vb_abc.py --voices donnart,donnacut,donnadrop
    python vb_abc.py --voices donnart,donnacut --only 5,8,12,17,25,31,37
    python vb_abc.py --voices donnart,donnacut --hard
"""
import argparse
import json
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA  # noqa: E402
import vb_listen as L  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def corpus_lines(n):
    """The held-out lines vb_asrcheck measures on. Same seed, same filter."""
    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    sel = set(json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
    held = [x for x in rows
            if x["source"] == "existing" and x["id"] not in sel
            and 6 <= len(x["text"].split()) <= 22]
    rnd = random.Random(4242)
    return [x["text"] for x in rnd.sample(held, min(n, len(held)))]


def main():
    ap = argparse.ArgumentParser()
    # ⚠ CURRENT ARM, PREVIOUS ARM, AND THE INVARIANT. Rendering every arm ever
    # built is wasted wall-clock and unreadable output; the superseded ones stay
    # on disk and can be named explicitly when a specific regression is being
    # chased. jill is not an arm -- she is the scale, and without her a change
    # in the numbers cannot be told from a change in the instrument.
    ap.add_argument("--voices", default="jill,donnasfix,donnasfix2",
                    help="comma list; the order is the PLAYBACK order")
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--hard", action="store_true",
                    help="use vb_listen's stress sentences instead")
    ap.add_argument("--only", default="",
                    help="restrict to these 1-based line numbers, e.g. 5,8,12")
    ap.add_argument("--out", default=r"/home/wags/ctmp/donna_abc")
    ap.add_argument("--gap-ms", type=int, default=400,
                    help="between builds of the same line")
    ap.add_argument("--line-gap-ms", type=int, default=1200)
    ap.add_argument("--workers", type=int,
                    default=min(24, os.cpu_count() or 4))
    a = ap.parse_args()

    voices = [s.strip() for s in a.voices.split(",") if s.strip()]
    missing = [v for v in voices if v not in L.VOICES]
    if missing:
        print(f"not in vb_listen.VOICES: {', '.join(missing)}", file=sys.stderr)
        return 1
    for v in voices:
        d = L.VOICES[v]
        if not (d / f"{v}.vin").is_file():
            print(f"no build at {d / (v + '.vin')}", file=sys.stderr)
            return 1

    texts = L.HARD if a.hard else corpus_lines(a.n)
    keep = None
    if a.only:
        keep = {int(x) for x in a.only.replace(" ", "").split(",") if x}
        texts = [(i, t) for i, t in enumerate(texts, 1) if i in keep]
    else:
        texts = list(enumerate(texts, 1))
    if not texts:
        print("no lines selected", file=sys.stderr)
        return 1

    out = os.path.abspath(a.out)
    lines_d, pairs_d = os.path.join(out, "lines"), os.path.join(out, "pairs")
    for d in (out, lines_d, pairs_d):
        os.makedirs(d, exist_ok=True)

    jobs = [(i, t, v, os.path.join(lines_d, f"{i:02d}_{v}.wav"))
            for i, t in texts for v in voices]
    print(f"{len(texts)} lines x {len(voices)} builds = {len(jobs)} renders")

    fails = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for (i, _t, v, p), (_ok, err) in zip(
                jobs, ex.map(lambda j: L.render(j[2], j[1], j[3]), jobs)):
            if err:
                fails.append((i, v, err))
    # ⚠ A MISSING RENDER MUST NOT BECOME SILENCE IN THE REEL. A build that
    # refuses a line is the single most interesting thing that can happen here,
    # and splicing a gap where it should be hides it completely.
    if fails:
        print(f"⚠ {len(fails)} render(s) FAILED -- those lines are excluded "
              f"from every reel:")
        for i, v, err in fails[:12]:
            print(f"    line {i:02d} {v}: {err}")
    dead = {i for i, _v, _e in fails}

    sr = ch = sw = None
    per_voice = {v: b"" for v in voices}
    reel = b""
    man = ["A/B listening set", "",
           f"playback order: {' -> '.join(voices)}",
           f"gap {a.gap_ms} ms between builds, {a.line_gap_ms} ms between "
           f"lines", ""]
    for i, t in texts:
        if i in dead:
            man.append(f"{i:02d}  [SKIPPED -- a build failed to render it]  {t}")
            continue
        chunk = b""
        for k, v in enumerate(voices):
            p = os.path.join(lines_d, f"{i:02d}_{v}.wav")
            sr, ch, sw, frames = L.read_wav(p)
            if k:
                chunk += L.silence(sr, ch, sw, a.gap_ms)
            chunk += frames
            per_voice[v] += frames + L.silence(sr, ch, sw, a.line_gap_ms)
        L.write_wav(os.path.join(pairs_d, f"{i:02d}_abc.wav"), sr, ch, sw,
                    chunk)
        reel += chunk + L.silence(sr, ch, sw, a.line_gap_ms)
        man.append(f"{i:02d}  {t}")

    if sr is None:
        print("nothing rendered", file=sys.stderr)
        return 1
    L.write_wav(os.path.join(out, "reel_abc.wav"), sr, ch, sw, reel)
    for v in voices:
        L.write_wav(os.path.join(out, f"reel_{v}.wav"), sr, ch, sw,
                    per_voice[v])
    with open(os.path.join(out, "MANIFEST.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(man) + "\n")

    n = len(texts) - len(dead)
    print(f"\n{out}")
    print(f"  reel_abc.wav          {len(reel) / 2 / sr:6.1f}s   "
          f"{n} lines, {' -> '.join(voices)} each")
    for v in voices:
        print(f"  reel_{v + '.wav':<17s} {len(per_voice[v]) / 2 / sr:6.1f}s   "
              f"that build alone, end to end")
    print(f"  pairs/                {n} files, one per line")
    print(f"  lines/                {n * len(voices)} individual renders")
    print("  MANIFEST.txt          index -> text")
    return 0


if __name__ == "__main__":
    sys.exit(main())
