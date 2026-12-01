"""Make a build dir discoverable by `vb_listen`.

Discovery is `<dir>/<dirname>.vin`, so an arm sitting in `/home/wags/ctmp/crsmara_X`
with a `crsmara.vin` inside is invisible to every tool that resolves by name --
`vb_slotsrc`, `vb_whyslot`, `vb_seamf0`. This hard-links the four files under
`reveng/en-US/<name>/<name>.*`, which costs no disk and cannot drift from the
build it points at.
"""
import os
import sys
import shutil
from pathlib import Path

REVENG = Path(r"/home/wags/Documents/Speechify/reveng/en-US")


def link(src, dst):
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def main():
    for spec in sys.argv[1:]:
        src = Path(spec)
        name = src.name
        vins = sorted(src.glob("*.vin"))
        if not vins:
            print(f"{name}: no .vin in {src}")
            continue
        # ⚠ the stem inside the dir is NOT always `crsmara`: vb_vcfarm names
        # its arms after the variant, so read it rather than assume it.
        stem = vins[0].stem
        out = REVENG / name
        out.mkdir(parents=True, exist_ok=True)
        n = 0
        for a, b in ((f"{stem}.vin", f"{name}.vin"),
                     (f"{stem}8.vdb", f"{name}8.vdb"),
                     (f"{stem}.vcf", f"{name}.vcf"),
                     (f"{stem}.keys", f"{name}.keys")):
            p = src / a
            if p.is_file():
                link(p, out / b)
                n += 1
        print(f"{name}: {n} files ({stem} -> {name}) -> {out}")


if __name__ == "__main__":
    main()
