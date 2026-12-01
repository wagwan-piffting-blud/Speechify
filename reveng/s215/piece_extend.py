"""A piece (restore/pieces/NAME.json + .npy) made one half-phone longer at its end, from the same clip, so that it
ends on a whole sound. A recording that stops on a lone first half leaves that unit without its second half, and the
selector's rule for which half a unit is (halves paired inside a sound, prsl_audit.own_keys) then takes it for a
second half: it is never offered where it belongs. The added half is the clip's own audio right after the piece,
i.e. what 2.1.5 played there (the voice's unit TRUTH_UNIT, heard through the clip); labels keep saying TRUTH_UNIT.
  python piece_extend.py SRC_NAME NEW_NAME SOUND DUR_MS TRUTH_UNIT RESUME_UNIT RIGHT_SOUND RIGHT_HALF
     TRUTH_UNIT / RESUME_UNIT in the RETAIL voice's numbering, as left_unit / resume_unit of the piece are"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

PIECES = Path("/home/wags/ctmp/s2lab/restore/pieces")
WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")


def main():
    src, new, sound, dur, truth, resume, rs, rh = sys.argv[1:9]
    dur, truth, resume, rh = int(dur), int(truth), int(resume), int(rh)
    assert not (PIECES / f"{new}.json").exists(), "that piece name is taken"
    P = json.loads((PIECES / f"{src}.json").read_text())
    last = P["units"][-1]
    assert last["phone"] == sound and last["half"] == 0, "the piece does not end on a first half of that sound"
    P["units"].append({"phone": sound, "half": 1, "start_ms": P["ms"], "dur_ms": dur, "slot": last["slot"] + 1, "truth_unit": truth})
    P.update(name=new, ms=P["ms"] + dur, k=len(P["units"]), resume_unit=resume, right_sound=rs, right_half=rh)
    y, sr = sf.read(WAV / f"{P['ref_stem']}.wav", dtype="float32")
    assert sr == 8000
    if y.ndim > 1:
        y = y.mean(axis=1)
    pcm = np.clip(np.round(y[P["a"]:P["a"] + 8 * P["ms"]] * P["gain"] * 32768), -32768, 32767).astype(np.int16)
    old = np.load(PIECES / f"{src}.npy")
    assert np.array_equal(pcm[:len(old)], old)
    np.save(PIECES / f"{new}.npy", pcm)
    (PIECES / f"{new}.json").write_text(json.dumps(P))
    print(f"{new}: {P['ms']} ms, {P['k']} units: " + " ".join(f"{u['phone']}{'LR'[u['half']]}:{u['dur_ms']}" for u in P["units"]))


if __name__ == "__main__":
    main()
