"""Tier 3 test: cut out of a 2.1.5 clip a stretch that comes from a recording the retail voice does not have at all,
as a NEW recording. Scratch output only.
The stretch lies between two runs of voice units 2.1.5 demonstrably plays: LEFT (its last unit ends where the piece
starts) and RIGHT (a run known to be played after it). Both are pinned to the sample in the clip. The voice's
recording of RIGHT may be played from earlier than the given run, so the units before it are checked one by one at
the positions the pin implies, and the piece ends where they stop matching.
In OUT/NAME/ (8 kHz): 1_piece.wav, 2_phrase_restored.wav (BEFORE units, the piece, the resumed run, AFTER units,
butted together), 3_noaa_2.1.5.wav, piece.json (for hole_restore16.py).
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python new_piece.py STEM TIME_S OUT NAME "text" LEFT_A-LEFT_B RIGHT_A-RIGHT_B
        [--before U,U-U,...] [--after U-U,...]"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

from hole_restore import locate, ncc  # noqa: E402
from tom_choice import arg  # noqa: E402

WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")
SR = 8000


def units_of(spec):
    out = []
    for a in filter(None, spec.split(",")):
        lo, hi = (int(x) for x in a.split("-")) if "-" in a else (int(a), int(a))
        out += list(range(lo, hi + 1))
    return out


def main():
    stem, t, root, name, text = sys.argv[1], float(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5]
    la, lb = (int(x) for x in sys.argv[6].split("-"))
    ra, rb = (int(x) for x in sys.argv[7].split("-"))
    st, du = (x.astype(np.int64) for x in voicedb.units()[:2])
    pcm = voicedb.tom8_pcm()
    y, _ = sf.read(WAV / f"{stem}.wav", dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    left = pcm[st[la]:st[lb] + du[lb]]
    o, c_left = locate(y, left, int(t * SR) - len(left))
    a = o + len(left)
    right = pcm[st[ra]:st[rb] + du[rb]]
    best = (-1.0, 0)
    for g in range(a, a + int(1.2 * SR), 200):
        oo, c = locate(y, right, g)
        best = max(best, (c, oo))
    c_right, o_r = best
    print(f"left run {la}-{lb} found at correlation {c_left:.2f}, ends {a / SR:.3f} s; right run {ra}-{rb} at {c_right:.2f}, starts {o_r / SR:.3f} s")
    resume = ra
    for v in range(ra - 1, ra - 12, -1):
        if st[v] + du[v] != st[v + 1]:
            break
        p = o_r - (st[ra] - st[v])
        c = ncc(y[p:p + du[v]], pcm[st[v]:st[v] + du[v]])
        ok = c >= 0.5 and resume == v + 1
        print(f"   unit {v} ({du[v] / 8:.0f} ms) at the implied place: correlation {c:5.2f}{'  played' if ok else ''}")
        if ok:
            resume = v
    b = o_r - (st[ra] - st[resume])
    gain = float(np.sqrt(np.mean(left ** 2))) / float(np.sqrt(np.mean(y[o:a] ** 2)) + 1e-9)
    piece = y[a:b] * gain
    print(f"piece: {a / SR:.3f}-{b / SR:.3f} s = {(b - a) / 8:.0f} ms, level x{gain:.2f}; the voice's recording resumes at unit {resume}")
    out = root / name
    out.mkdir(parents=True, exist_ok=True)
    cat = lambda us: [pcm[st[x]:st[x] + du[x]] for x in us]  # noqa: E731
    before, after = units_of(arg("--before", "")), list(range(resume, rb + 1)) + units_of(arg("--after", ""))
    sf.write(out / "1_piece.wav", piece, SR, subtype="PCM_16")
    sf.write(out / "2_phrase_restored.wav", np.concatenate(cat(before) + [piece] + cat(after)), SR, subtype="PCM_16")
    sf.write(out / "3_noaa_2.1.5.wav", y[max(0, a - 6400):b + 6400], SR, subtype="PCM_16")
    (out / "piece.json").write_text(json.dumps({"name": name, "text": text, "stem": stem, "a": int(a), "b": int(b), "gain": gain, "c_left": c_left,
                                                "c_right": c_right, "left": lb, "resume": int(resume), "before": before, "after": after}))
    print(f"files in {out}")


if __name__ == "__main__":
    main()
