"""Make a built voice readable by the decoder and the learned models: VOICE_DIR/mtcuf_data/{units.bin, tom8.f32}
(what MTCUF_DATA points at), from the built .vin / 8 kHz .vdb. Prints the two exports to use.
  python restore_env.py VOICE_DIR [--name tomnoaa]"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

from tom_choice import arg  # noqa: E402

DUMP = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_dump_voice"


def main():
    vd = Path(sys.argv[1])
    name = arg("--name", "tomnoaa")
    out = vd / "mtcuf_data"
    out.mkdir(exist_ok=True)
    st, du, ph = voicedb.build_unit_table(vd / f"{name}.vin", vd / f"{name}8.vdb", DUMP)
    n, nl = voicedb.write_units_bin(st, du, ph, out / "units.bin")
    pcm = voicedb.tom8_pcm(vd / f"{name}8.vdb")
    pcm.astype(np.float32).tofile(out / "tom8.f32")
    print(f"{n} units ({int((st < 0).sum())} without audio), {nl} labels, {len(pcm) / 8000:.1f} s of audio -> {out}")
    print(f"export MTCUF_DATA={out}")
    print(f"export TOM_VOICE={vd}")


if __name__ == "__main__":
    main()
