"""A new_piece.py piece (audio from a recording the retail voice lacks) made ready for tom_restore_build.py --pieces:
its audio on the whole-ms grid and its half-phone units (which sounds: the clip's slots between the unit played
before the piece and the unit the voice resumes at; how long: hole_units.py's rule A, scaled to the piece).
-> restore/pieces/NAME.npy (int16, 8 kHz) and NAME.json
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python piece_units.py PIECE_DIR [PIECE_DIR ...]"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from hole_units import Lengths, split

WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")
OUT = Path("/home/wags/ctmp/s2lab/restore/pieces")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    L = Lengths()
    for d in sys.argv[1:]:
        P = json.loads((Path(d) / "piece.json").read_text())
        st, pos, la, _ = L.clip(P["stem"])
        lefts = [s for s, q in pos.items() if q["unit"] == P["left"]]
        best = None
        for s in lefts:
            for k in range(1, 40):
                # the resumed unit itself is often unlabelled in the clip; its successors identify the slot
                if any(pos.get(s + k + j, {}).get("unit") == P["resume"] + j for j in (0, 1, 2)):
                    cand = (abs(pos[s + 1]["start"] - P["a"]) if "start" in pos.get(s + 1, {}) else 0, s, s + k)
                    best = cand if best is None or cand < best else best
                    break
        if best is None:
            print(f"{P['name']}: the clip's labels do not show unit {P['left']} followed by {P['resume']}; skipped")
            continue
        _, s0, s1 = best
        sl = list(range(s0 + 1, s1))
        H = int(round((P["b"] - P["a"]) / 8))
        y, _ = sf.read(WAV / f"{P['stem']}.wav", dtype="float32")
        if y.ndim > 1:
            y = y.mean(axis=1)
        pcm = np.clip(np.round(y[P["a"]:P["a"] + 8 * H] * P["gain"] * 32768), -32768, 32767).astype(np.int16)
        assert len(pcm) == 8 * H
        durs = split(la[sl], H)
        units, t = [], 0
        for x, dur in zip(sl, durs):
            units.append({"phone": st[x // 2][0], "half": x % 2, "start_ms": int(t), "dur_ms": int(dur), "slot": int(x)})
            t += int(dur)
        ctx = [st[x // 2][0] for x in (s0 - 2, s0, s1, s1 + 2)]
        np.save(OUT / f"{P['name']}.npy", pcm)
        (OUT / f"{P['name']}.json").write_text(json.dumps({"name": P["name"], "ref_stem": P["stem"], "ms": H, "k": len(units), "left_unit": P["left"], "a": P["a"], "gain": P["gain"],
                                                            "resume_unit": P["resume"], "left_sound": st[s0 // 2][0], "left_half": s0 % 2,
                                                            "right_sound": st[s1 // 2][0], "right_half": s1 % 2, "around": ctx, "units": units}))
        print(f"{P['name']}: {H} ms, {len(units)} units after {st[s0 // 2][0]}{'LR'[s0 % 2]} before {st[s1 // 2][0]}{'LR'[s1 % 2]}: "
              + " ".join(f"{u['phone']}{'LR'[u['half']]}:{u['dur_ms']}" for u in units))


if __name__ == "__main__":
    main()
