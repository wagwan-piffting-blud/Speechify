"""Where the Tom-BWE scripts read and write. Generated files go under <system temp dir> (tempfile.gettempdir());
each location can be moved with the environment variable named beside it.
  python tb_paths.py tom8    write TOM8 (the whole tom8.vdb data chunk decoded to float32) if it is not there
  python tb_paths.py ref8    the same for the teacher's 8 kHz channel reference (BWE_VOICE)"""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BUILD_TOOLS = REPO / "en-US" / "crysmara" / "build_tools"
CKPT = HERE / "checkpoint" / "g_00020000"
CKPT_AVA = HERE / "checkpoint" / "ava" / "g_00020000"

# The Nuance Vocalizer Expressive voice that teaches the expander: tom (the shipped g_00020000) or ava (for female
# Speechify voices). Each is extracted from its voicebank .dat; ref8 is the 8 kHz bank whose channel the training
# input is matched to (prep.py eq).
VOICE = os.environ.get("BWE_VOICE", "tom")
VE = Path(os.environ.get("VE_DIR", "/home/wags/Documents/VocalizerVE/VE"))
VOICEBANK = Path(os.environ.get("VE_VOICEBANK", "/home/wags/Documents/VocalizerVE/voicebank"))
_COMP = VE / "languages" / "enu" / "speech" / "components"
TEACHERS = {
    "tom": {"dat": _COMP / "enu_tom_premium-high_1-0-2.dat", "tail": 0xEE8F2C, "ref8": "en-US/tom/tom8.vdb"},
    "ava": {"dat": _COMP / "enu_ava_premium-high_1-0-1.dat", "tail": 0x32972D8, "ref8": "en-US/jill/jill8.vdb"},
}
TEACHER = TEACHERS[VOICE]
# Training data: VE_TOM_WORK for Tom, VE_AVA_WORK for Ava.
WORK = Path(os.environ.get(f"VE_{VOICE.upper()}_WORK", Path(tempfile.gettempdir()) / f"nuance_{VOICE}"))
# Listening pages, the decoded tom8 cache and rebuilt banks.
SCRATCH = Path(os.environ.get("TOMBWE_SCRATCH", Path(tempfile.gettempdir()) / "tombwe"))
LISTEN = SCRATCH / "listen"
TOM8 = SCRATCH / "tom8_f32.npy"
REF8 = SCRATCH / f"{Path(TEACHER['ref8']).stem}_f32.npy"
# The AudioSR tom16.vdb (linear PCM16) of 2026-10, which the October diagnostics compare against and build_vdb.py
# takes its layout from. It is no longer in the repo.
ASR = Path(os.environ.get("TOMBWE_AUDIOSR16", SCRATCH / "audiosr_tom16.vdb"))
SYNTH = os.environ.get("SPFY_SYNTH", "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
# The AT&T NaturalVoices 5.1 Tom work tree (packs, ear_fixer state) used by att_ab_page.py.
T51 = Path(os.environ.get("ATT_T51", "/home/wags/ctmp/t51"))


def make_tom8(vdb=REPO / "en-US" / "tom" / "tom8.vdb", out=TOM8):
    import numpy as np
    sys.path.insert(0, str(BUILD_TOOLS))
    from skin_bake import vdb_parts
    buf, chunks, ents = vdb_parts(vdb)
    d = next(o for f, o, s in chunks if f == b"data")
    u = ~np.frombuffer(buf, np.uint8, count=ents[-1][0], offset=d).astype(np.int32) & 0xFF
    t = (((u & 0x0F) << 3) + 0x84) << ((u & 0x70) >> 4)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.save(out, np.where(u & 0x80, 0x84 - t, t - 0x84).astype(np.float32))
    print(f"wrote {out}")


if __name__ == "__main__" and sys.argv[1:] in (["tom8"], ["ref8"]):
    out = TOM8 if sys.argv[1] == "tom8" else REF8
    if out.is_file():
        print(f"{out} is already there")
    else:
        make_tom8(REPO / TEACHER["ref8"] if out == REF8 else REPO / "en-US" / "tom" / "tom8.vdb", out)
