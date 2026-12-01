#!/usr/bin/env python3
"""Sweep a VCF weight on one arm and report the accent for each value.

The size cut is done and both files fit; what it cost is the "NAtional" rise,
+6.88 -> +4.37 st. A VCF weight is per-voice engine configuration that both
engines read, so an arm costs 50 kB and no rebuild -- and the inventory is not
merely identical between arms, it is the same blocks on disk. That makes this a
controlled sweep of the cost function against a fixed inventory.

⚠ THE BASELINE VALUE IS IDENTIFIED BY THE RENDER, NOT ASSUMED. Whichever arm
renders byte-identical to the untouched voice is sitting on the shipped value.
"""
import hashlib
import subprocess
import sys
from pathlib import Path

SYNTH = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
VCFARM = (r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild"
          r"/vb_vcfarm.py")
PITCH = (r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild"
         r"/vb_pitchcmp.py")
TEXT = "the national weather service"


def sh(args):
    return subprocess.run(args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def render_md5(d, stem):
    out = Path(r"/home/wags/ctmp") / f"_sw_{stem}.wav"
    src = Path(r"/home/wags/ctmp/_sw_text.txt")
    src.write_text(TEXT + "\n", encoding="utf-8")
    sh([SYNTH, str(d / f"{stem}.vin"), str(d / f"{stem}8.vdb"),
        str(d / f"{stem}.vcf"), "-f", str(src), str(out)])
    if not out.is_file():
        return "(no render)"
    return hashlib.md5(out.read_bytes()).hexdigest()[:12]


def accent(spec):
    r = sh([sys.executable, PITCH, "--voice", spec, "--text", TEXT])
    peak = mean = med = "?"
    for line in (r.stdout + r.stderr).splitlines():
        s = line.strip()
        if s.startswith("national"):
            parts = s.split()
            peak, mean = parts[1], parts[3]
        elif "median F0" in s:
            med = s.split("=")[-1].strip()
    return peak, mean, med


def main():
    voice = sys.argv[1]
    key = sys.argv[2]
    values = sys.argv[3].split(",")
    base = Path(voice)
    base_stem = sorted(base.glob("*.vin"))[0].stem
    print(f"{voice}  key {key}")
    b_md5 = render_md5(base, base_stem)
    b_peak, b_mean, b_med = accent(voice)
    print(f"  {'value':>8s}  {'wav md5':>12s}  {'national peak':>13s}  "
          f"{'mean':>6s}  {'median F0':>9s}")
    print(f"  {'SHIPPED':>8s}  {b_md5:>12s}  {b_peak:>13s}  {b_mean:>6s}  "
          f"{b_med:>9s}")
    for v in values:
        name = f"{base_stem}_k{v.replace('.', 'p').replace('-', 'm')}"
        r = sh([sys.executable, VCFARM, "--voice", voice, "--set",
                f"{key}={v}", "--name", name, "--out", r"/home/wags/ctmp"])
        d = Path(r"/home/wags/ctmp") / name
        if not d.is_dir():
            print(f"  {v:>8s}  arm failed: {r.stdout.strip()[:60]} "
                  f"{r.stderr.strip()[:60]}")
            continue
        m = render_md5(d, name)
        p, mn, md = accent(str(d))
        same = "  == shipped" if m == b_md5 else ""
        print(f"  {v:>8s}  {m:>12s}  {p:>13s}  {mn:>6s}  {md:>9s}{same}")


if __name__ == "__main__":
    main()
