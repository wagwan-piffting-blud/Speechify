#!/usr/bin/env python3
"""ONE predicate for "is this stem synthetic?", mirroring the engine's.

⭐ ALLOW-LIST, NOT DENY-LIST. The tools used to ask
`name.startswith(("st2_", "rvc_"))`, which means every NEW synthetic source
silently counts as REAL until someone remembers to add its prefix. That is how
`--rvc-policy prefer-real` came to protect nothing for tom while its log
reported `converted (rvc_*): 0` and read clean.

So the question is inverted, exactly as `spfy_vb_stem_is_synth` in
`spfy/src/vb/vb_chunk.c` asks it: **does this stem have the shape of a REAL
recording?** Anything else is synthetic, including sources that do not exist
yet. `el_genph_*` (ElevenLabs) needed no change here; neither will the next one.

Two REAL shapes, and only two:

    <5 digits>_<UPPER>...      archive cut   00000_KEC49_cycle_2016_0001
    <3 lower>_<8+ digits>...   wayback feed  lwx_20120204060659_WBCHWRNW6

⛔ `spfy/src/vb/vb_chunk.c` IS THE AUTHORITY. This file mirrors it. Run
`py vb_stemclass.py --verify-against-c` to prove the two agree on every branch
plus fuzz; that harness extracts the function from the live .c, so it fails if
either side drifts.

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import os
import random
import string
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
C_SOURCE = REPO / "spfy" / "src" / "vb" / "vb_chunk.c"


def _at(s, i):
    """C string indexing: past the end reads the NUL terminator."""
    return s[i] if i < len(s) else "\0"


def stem_is_synth(stem):
    """True when the stem is NOT one of the two real-recording shapes."""
    if stem is None:
        return True

    if "0" <= _at(stem, 0) <= "9":
        for i in range(5):
            if not ("0" <= _at(stem, i) <= "9"):
                return True
        if _at(stem, 5) != "_":
            return True
        return not ("A" <= _at(stem, 6) <= "Z")

    for i in range(3):
        if not ("a" <= _at(stem, i) <= "z"):
            return True
    if _at(stem, 3) != "_":
        return True
    digits = 0
    i = 4
    while "0" <= _at(stem, i) <= "9":
        digits += 1
        i += 1
    return digits < 8


def stem_is_real(stem):
    return not stem_is_synth(stem)


def _extract_c_function():
    lines = C_SOURCE.read_text(encoding="utf-8", errors="replace").splitlines()
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith("int spfy_vb_stem_is_synth("):
            start = i
            break
    if start is None:
        sys.exit(f"could not find spfy_vb_stem_is_synth in {C_SOURCE}")
    for j in range(start, len(lines)):
        if lines[j] == "}":
            return "\n".join(lines[start:j + 1])
    sys.exit("unterminated function body")


def _build_harness(workdir):
    body = _extract_c_function()
    src = Path(workdir) / "harness.c"
    src.write_text(
        "#include <stdio.h>\n#include <string.h>\n#include <stddef.h>\n\n"
        + body
        + "\n\nint main(void){\n"
        "    char buf[512];\n"
        "    while (fgets(buf, sizeof buf, stdin)) {\n"
        "        size_t n = strlen(buf);\n"
        "        while (n && (buf[n-1]=='\\n' || buf[n-1]=='\\r')) buf[--n]=0;\n"
        "        printf(\"%d\\n\", spfy_vb_stem_is_synth(buf));\n"
        "    }\n"
        "    return 0;\n"
        "}\n", encoding="utf-8")

    exe = Path(workdir) / "harness.exe"
    gcc = os.environ.get("GCC", "gcc")
    r = subprocess.run([gcc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                        "-O1", str(src), "-o", str(exe)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"harness build failed:\n{r.stdout}\n{r.stderr}")
    if r.stderr.strip():
        sys.exit(f"harness build emitted warnings:\n{r.stderr}")
    return exe


def _cases():
    """Every branch, then fuzz. A test that cannot fail is not a test."""
    fixed = [
        "",
        "a", "ab", "abc", "abc_", "abc_1", "abc_1234567", "abc_12345678",
        "lwx_20120204060659_WBCHWRNW6",
        "akq_20041105142259_WBCHWRSBY",
        "00000_KEC49_cycle_2016_0001",
        "00000_kec49_cycle_2016_0001",
        "0000_KEC49", "000000_KEC49", "00000KEC49", "00000_", "00000_9",
        "st2_genph_4000", "rvc_genph_4000", "el_genph_4000",
        "genph_4000", "place_0001", "ST2_genph_4000",
        "abc_12345678x", "abcd_12345678", "ab_12345678",
        "zzz_99999999", "zzz_9999999",
    ]
    rng = random.Random(20260829)
    alpha = string.ascii_letters + string.digits + "_-=."
    fuzz = ["".join(rng.choice(alpha) for _ in range(rng.randint(0, 24)))
            for _ in range(20000)]
    return fixed + fuzz


def _verify():
    with tempfile.TemporaryDirectory() as td:
        exe = _build_harness(td)
        cases = _cases()
        payload = "\n".join(cases) + "\n"
        r = subprocess.run([str(exe)], input=payload,
                           capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"harness run failed: {r.stderr}")
        got = r.stdout.split()
        if len(got) != len(cases):
            sys.exit(f"harness returned {len(got)} results for "
                     f"{len(cases)} cases")

        bad = []
        for stem, c in zip(cases, got):
            p = 1 if stem_is_synth(stem) else 0
            if p != int(c):
                bad.append((stem, int(c), p))

        print(f"C source   : {C_SOURCE}")
        print(f"cases      : {len(cases)} "
              f"({len(cases) - 20000} fixed + 20000 fuzz)")
        real = sum(1 for s in cases if not stem_is_synth(s))
        print(f"classed REAL by both: {real}   SYNTH: {len(cases) - real}")
        if real == 0:
            sys.exit("REFUSED: no case classed REAL - the test cannot fail")
        if bad:
            print(f"\nDISAGREEMENTS: {len(bad)}")
            for stem, c, p in bad[:20]:
                print(f"  {stem!r:40s} C={c} py={p}")
            sys.exit(1)
        print("\nagree on every case")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify-against-c", action="store_true")
    ap.add_argument("stems", nargs="*")
    args = ap.parse_args()

    if args.verify_against_c:
        _verify()
        return
    if not args.stems:
        ap.error("give stems to classify, or --verify-against-c")
    for s in args.stems:
        print(f"{'SYNTH' if stem_is_synth(s) else 'REAL '}  {s}")


if __name__ == "__main__":
    main()
