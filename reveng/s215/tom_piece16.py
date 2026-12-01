"""The 16 kHz audio of a recording added by tom_piece_build.py, made the way tom16.vdb's own entries were: the 8 kHz
audio through the Tom-trained expander (tom16_restore_build.py's), here with 200 ms of the source clip either side so
the model sees real audio across both ends; only the recording itself (its 20 ms pads included) is kept. The
recording's entry in VOICE_DIR/NAME16.vdb (the last one) is replaced; nothing else in the file changes.
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python tom_piece16.py VOICE_DIR PIECE [--name tomnoaa] [--ckpt PATH] [--wav OUT.wav]"""
import json
import struct
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
sys.path.insert(0, "/home/wags/Documents/Speechify/en-US/crysmara/build_tools")
import vb_vin as V  # noqa: E402
from spz import decode_entry, encode_entry  # noqa: E402

from tom16_restore_build import expander  # noqa: E402
from tom_choice import arg  # noqa: E402
from tom_piece_build import PAD, PIECES, WAV  # noqa: E402
from tom_restore_build import rd, ulaw_tables, wr  # noqa: E402

CTX = 1600


def main():
    vd, piece = Path(sys.argv[1]), sys.argv[2]
    name = arg("--name", "tomnoaa")
    P = json.loads((PIECES / f"{piece}.json").read_text())
    pc = next(x for x in json.loads((vd / "build.json").read_text())["pieces"] if x["name"] == piece)
    H = P["ms"]
    y, sr = sf.read(WAV / f"{P['ref_stem']}.wav", dtype="float32")
    assert sr == 8000
    if y.ndim > 1:
        y = y.mean(axis=1)
    a = P["a"]
    lo, hi = a - PAD, a + 8 * H + PAD
    wide = np.clip(np.round(y[lo - CTX:hi + CTX] * P["gain"] * 32768), -32768, 32767).astype(np.int16)
    # the voice's own 8 kHz copy of the recording must be this audio (u-law coded)
    D8 = V.Riff(rd(vd / f"{name}8.vdb"))
    ix, dat = D8.get(b"indx"), D8.get(b"data")
    p, ents = 4, []
    while p + 6 <= len(ix):
        o, nl = struct.unpack_from("<IH", ix, p)
        ents.append((o, ix[p + 6:p + 6 + nl].decode("latin-1")))
        p += 6 + nl
    k8 = next(i for i, e in enumerate(ents) if e[1] == pc["rec_name"])
    own = ulaw_tables()[np.frombuffer(dat[ents[k8][0]:ents[k8 + 1][0]], np.uint8)]
    assert len(own) == hi - lo and np.abs(own - wide[CTX:-CTX].astype(np.int32)).max() <= 1100, "the voice's 8 kHz recording is not the clip's audio"
    expand = expander(Path(arg("--ckpt", "/home/wags/ctmp/s2lab/tombwe_ckpt/g_00020000")))
    full = expand(wide.astype(np.float64) / 32768.0)
    file16 = np.asarray(full[2 * CTX:2 * CTX + 2 * (hi - lo)], np.int16)
    assert len(file16) == 2 * (hi - lo)
    blob = encode_entry(file16, [(0, len(file16))])
    assert np.array_equal(np.asarray(decode_entry(blob), np.int16), file16)
    D = V.Riff(rd(vd / f"{name}16.vdb"))
    d16 = D.get(b"data")
    n16, tot = struct.unpack_from("<II", d16, 4)
    tab = np.frombuffer(d16, "<u4", 2 * n16, 12).reshape(n16, 2).copy()
    blobs = d16[12 + 8 * n16:]
    ix16 = D.get(b"indx")
    p, e16 = 4, []
    while p + 6 <= len(ix16):
        o, nl = struct.unpack_from("<IH", ix16, p)
        e16.append((o, ix16[p + 6:p + 6 + nl].decode("latin-1")))
        p += 6 + nl
    assert e16[-2][1] == pc["rec_name"] and int(tab[-1, 0]) + int(tab[-1, 1]) == len(blobs), "the recording is not the 16 kHz file's last entry"
    old = np.asarray(decode_entry(blobs[int(tab[-1, 0]):]), np.int16)
    assert len(old) == len(file16)
    tab[-1, 1] = len(blob)
    D.set(b"data", b"SPZ1" + struct.pack("<II", n16, tot) + tab.astype("<u4").tobytes() + blobs[:int(tab[-1, 0])] + blob)
    wr(vd / f"{name}16.vdb", D.to_bytes())
    c = np.corrcoef(old.astype(float), file16.astype(float))[0, 1]
    print(f"{pc['rec_name']}: 16 kHz entry replaced ({len(file16) / 16:.0f} ms, {len(blob)} bytes); against the entry it replaces: correlation {c:.3f}")
    if arg("--wav", ""):
        sf.write(arg("--wav", ""), file16, 16000)


if __name__ == "__main__":
    main()
