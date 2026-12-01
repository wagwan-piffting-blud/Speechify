#!/usr/bin/env python3
"""Concatenate the SELECTED units' own audio, bypassing the engine entirely.

This splits the two remaining possibilities cleanly, and it is the test that
should have been run before any of the structural ones:

    reconstruction intelligible  -> the inventory and the selection are sound;
                                    the fault is in the engine's rendering of
                                    THIS voice (prosody, WSOLA, run emission).
    reconstruction also nonsense -> the fault is in the inventory: a unit's
                                    (phone_center, local_pos, dur_like) does
                                    not describe the audio it points at.

No prosody, no WSOLA, no duration modification -- just the mu-law spans the
unit records name, in the order the DP chose them. Vendor Jill is rendered the
same way as the control: her reconstruction sets what "as good as this method
gets" sounds like, so a bad result for us only counts if hers is good.

    python vb_reconstruct.py --n 6
    python vb_asrcheck.py --dir /home/wags/ctmp/vb_reconstruct --voices jill,jillrt
"""
import argparse
import audioop
import json
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_listen as L  # noqa: E402
import vb_joins as J  # noqa: E402
from vb_addrcheck import read_indx  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def load(name):
    d = L.VOICES[name]
    vin = V.Riff(V.read_encoded(d / f"{name}.vin"))
    vdb = V.Riff(V.read_encoded(d / f"{name}8.vdb"))
    ver, udata = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(udata) // stride
    raw = np.frombuffer(udata, dtype=np.uint8,
                        count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    fi = raw[:, off["file_idx"]].astype(np.int64) \
        | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8)
    lp = raw[:, off["local_pos"]].astype(np.int64) \
        | (raw[:, off["local_pos"] + 1].astype(np.int64) << 8)
    dl = raw[:, off["dur_like"]].astype(np.int64) \
        | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8)
    indx = read_indx(vdb)
    starts = np.array([o for o, _ in indx], dtype=np.int64)
    return fi, lp, dl, n, len(indx) - 1, starts, vdb.get(b"data")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--voices", default="jill,jillrt")
    ap.add_argument("--out", default=str(SCRATCH / "vb_reconstruct"))
    a = ap.parse_args()

    rows = json.loads(
        (DATA / "vb_corpus.json").read_text(encoding="utf-8"))["rows"]
    sel = set(json.loads(
        (DATA / "vb_selection.json").read_text(encoding="utf-8"))["ids"])
    held = [x for x in rows
            if x["source"] == "existing" and x["id"] not in sel
            and 6 <= len(x["text"].split()) <= 22]
    rnd = __import__("random").Random(4242)
    texts = [x["text"] for x in rnd.sample(held, min(a.n, len(held)))]

    out = a.out
    os.makedirs(out, exist_ok=True)
    for voice in [s.strip() for s in a.voices.split(",") if s.strip()]:
        fi, lp, dl, n, n_rec, starts, data = load(voice)
        for i, t in enumerate(texts, 1):
            picks = J.picks_for(voice, t)
            if not picks:
                continue
            buf = bytearray()
            used = 0
            for _ph, _sl, u in picks:
                if u >= n or fi[u] >= n_rec:
                    continue
                base = int(starts[fi[u]])
                s = base + int(lp[u]) * 8
                e = min(base + (int(lp[u]) + max(1, int(dl[u]))) * 8,
                        int(starts[fi[u] + 1]))
                if e > s:
                    buf.extend(data[s:e])
                    used += 1
            if not buf:
                continue
            pcm = audioop.ulaw2lin(bytes(buf), 2)
            p = os.path.join(out, f"{i:02d}_{voice}.wav")
            with wave.open(p, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(8000)
                w.writeframes(pcm)
            print(f"  {voice:<8s} {i:02d}  {used:3d} units  "
                  f"{len(pcm)/16000.0:5.2f}s  {t[:48]}")
    print(f"\n  wrote to {out}")
    print(f"  now: python vb_asrcheck.py --dir \"{out}\" "
          f"--voices jill,jillrt --n {a.n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
