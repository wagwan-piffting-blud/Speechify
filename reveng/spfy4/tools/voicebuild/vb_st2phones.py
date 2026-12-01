#!/usr/bin/env python3
"""Turn `text_list.txt` into StyleTTS2's `train_list.txt` / `val_list.txt`.

ST2's front end is espeak ([[project_st2_frontend_is_espeak]]), so the lists it
trains on hold IPA with stress marks, not words:

    akq_..._011.wav|ɐkˈɑːmæk sˈʌni ænd fˈɪfti fˈɔːɹ|0

Runs on the TRAINING HOST rather than in the corpus builder, because espeak-ng
installs cleanly on Linux and awkwardly on Windows. Keep it that way: one place
that phonemises means one espeak version in play, and a corpus phonemised by
two different espeaks is two corpora.

⚠ THE VALIDATION SPLIT IS BY RECORDING, NOT BY SEGMENT. Segments cut from one
recording share a channel, a session and often a sentence; splitting at random
puts near-duplicates on both sides and the validation loss stops meaning
anything. `<stem>_<nnn>.wav` gives the recording for free.

    python vb_st2phones.py --dir /workspace/st2_tom --val-recordings 12
"""
import argparse
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

SEG = re.compile(r"^(.*)_(\d{3})\.wav$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--lang", default="en-us")
    ap.add_argument("--val-recordings", type=int, default=12)
    ap.add_argument("--seed", type=int, default=20260821)
    ap.add_argument("--batch", type=int, default=256)
    a = ap.parse_args()

    d = Path(a.dir)
    rows = []
    for ln in (d / "text_list.txt").read_text(encoding="utf-8").splitlines():
        if ln.count("|") == 2:
            rows.append(ln.split("|"))
    if not rows:
        print("no rows in text_list.txt", file=sys.stderr)
        return 1
    print(f"{len(rows):,} segments")

    from phonemizer.backend import EspeakBackend
    be = EspeakBackend(a.lang, preserve_punctuation=True, with_stress=True)

    out = []
    for i in range(0, len(rows), a.batch):
        chunk = rows[i:i + a.batch]
        ph = be.phonemize([c[1] for c in chunk])
        for (wav, _t, spk), p in zip(chunk, ph):
            p = " ".join(p.split())
            if p:
                out.append(f"{wav}|{p}|{spk}")
        if (i // a.batch) % 8 == 0:
            print(f"  {min(i + a.batch, len(rows)):,}/{len(rows):,}")
    print(f"  {len(out):,} phonemised")

    by_rec = defaultdict(list)
    for ln in out:
        m = SEG.match(ln.split("|")[0])
        by_rec[m.group(1) if m else ln].append(ln)
    recs = sorted(by_rec)
    random.Random(a.seed).shuffle(recs)
    val_recs = set(recs[:a.val_recordings])

    train = [l for r in recs if r not in val_recs for l in by_rec[r]]
    val = [l for r in recs if r in val_recs for l in by_rec[r]]
    (d / "train_list.txt").write_text("\n".join(train) + "\n", encoding="utf-8")
    (d / "val_list.txt").write_text("\n".join(val) + "\n", encoding="utf-8")
    print(f"  train {len(train):,} segments over {len(recs) - len(val_recs):,} "
          f"recordings")
    print(f"  val   {len(val):,} segments over {len(val_recs):,} recordings")
    print(f"  wrote train_list.txt / val_list.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
