"""Turn the selector's unit choices into audio, to LISTEN to how far it is from 2.1.5. Units are copied straight from
the voice and butted together (no smoothing), pauses between stretches are taken from the original clip's timing.
Per clip, in OUT_DIR: <stem>_1_noaa_2.1.5.wav (the original), <stem>_2_selector.wav, <stem>_3_stock_3.0.5_units.wav
(stock 3.0.5's unit choices rendered the same crude way, so the two renders differ only in the units chosen).
  MTCUF_DATA=/home/wags/Documents/mtcuf/data python render_picks.py PICKS.json OUT_DIR [--clips 3] [--max-s 45]"""
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

from tom_choice import DENSE, arg  # noqa: E402

WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")
SR = 8000


def main():
    picks = json.loads(Path(sys.argv[1]).read_text())
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    n_clips, max_s = int(arg("--clips", 3)), float(arg("--max-s", 45))
    st, du, _, _ = voicedb.units()
    pcm = voicedb.tom8()
    done = 0
    for stem in sorted(picks):
        info = sf.info(WAV / f"{stem}.wav")
        if info.duration > max_s or info.duration < 15:
            continue
        d = json.loads((DENSE / f"{stem}.json").read_text())
        pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
        for name, key in (("2_selector", "model"), ("3_stock_3.0.5_units", "stock")):
            pk = {int(k): v for k, v in picks[stem][key].items()}
            parts, prev_end, prev_chunk, right = [], None, None, [0, 0]
            for s in sorted(pos):
                q = pos[s]
                u = pk.get(s, -1)
                if u < 0:
                    continue
                if prev_chunk is not None and q["chunk"] != prev_chunk:
                    parts.append(np.zeros(max(0, min(q["start"] - prev_end, 2 * SR)), np.float32))
                parts.append(np.asarray(pcm[st[u]:st[u] + du[u]]))
                g = picks[stem]["gold"].get(str(s), -1)
                if g >= 0:
                    right[0] += 1
                    right[1] += g == u
                prev_end = q["start"] + int(du[q["unit"]]) if 0 <= q["unit"] < len(du) else q["start"]
                prev_chunk = q["chunk"]
            sf.write(out / f"{stem}_{name}.wav", np.concatenate(parts), SR, subtype="PCM_16")
            print(f"{stem} {name}: {sum(len(p) for p in parts) / SR:.1f} s, same unit as 2.1.5 at {100 * right[1] / max(right[0], 1):.1f}% of its confident half-phones")
        shutil.copyfile(WAV / f"{stem}.wav", out / f"{stem}_1_noaa_2.1.5.wav")
        txt = WAV / f"{stem}.txt"
        if txt.exists():
            shutil.copyfile(txt, out / f"{stem}.txt")
        done += 1
        if done >= n_clips:
            break


if __name__ == "__main__":
    main()
