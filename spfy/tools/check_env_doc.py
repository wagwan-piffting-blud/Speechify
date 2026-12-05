#!/usr/bin/env python3
"""Check that SPFY_README.md documents every SPFY_* environment variable.

Forward check: every string literal in spfy/src that starts with a SPFY_*
name (what spfy_env(), getenv(), GetEnvironmentVariable*() and the
SetEnvironmentVariable*() writers are handed, directly or through a table of
names) must appear in SPFY_README.md. Comments are skipped, so a name that is
only mentioned in a comment does not count as read.

Reverse check: every SPFY_* name SPFY_README.md mentions must still occur in a
tracked source file under spfy/ (C, Rust, Python, JS, CMake, shell), so a
variable whose reader was deleted does not stay documented.

Exit 0 when both hold, 1 with the offending names otherwise.

Usage:
    python spfy/tools/check_env_doc.py            # from the repo root
    python spfy/tools/check_env_doc.py --list     # print every name found
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "SPFY_README.md"
SRC = "spfy/src"

C_LIKE = {".c", ".h", ".cpp", ".rs"}
SOURCE_SUFFIXES = C_LIKE | {".py", ".js", ".mjs", ".sh", ".bat", ".cmake"}

# String literals that start with a SPFY_ name but are not environment
# variables.
NOT_ENV = {
    "SPFY_APPLY_JOIN_COST_WEIGHT",  # VCF key, read with spfy_vcf_f32
    "SPFY_E_NOMEM",                 # error codes
    "SPFY_E_OOB",
    "SPFY_FE_EMU",                  # compile define
    "SPFY_VERSION",                 # build stamp
    "SPFY_ASSETS_DIGEST",
    "SPFY_VB_DUR_PCT_MIN_N",        # C macro
    "SPFY_README",                  # the doc's own name
}

NAME = re.compile(r"SPFY_[A-Z0-9_]*[A-Z0-9]")
LEADING = re.compile(r"^SPFY_[A-Z0-9_]*[A-Z0-9]")


def tracked(prefix):
    """Tracked files under prefix; a plain walk when git is unavailable."""
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", prefix],
                             capture_output=True, check=True).stdout
        return [ROOT / p for p in out.decode("utf-8").split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        return [p for p in (ROOT / prefix).rglob("*") if p.is_file()]


def c_split(text):
    """(code with comments removed, string literal bodies) of C or Rust."""
    code, lits = [], []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            code.append(" ")
        elif c == "'":
            # A char literal; skip it so '"' does not open a string. Rust
            # lifetimes ('a) have no closing quote within two characters.
            if i + 3 < n and text[i + 1] == "\\":
                j = text.find("'", i + 3)
                j = i if j < 0 or j - i > 12 else j
            elif i + 2 < n and text[i + 2] == "'":
                j = i + 2
            else:
                j = i
            code.append(text[i:j + 1])
            i = j + 1
        elif c == '"':
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j:j + 2])
                    j += 2
                    continue
                if text[j] == "\n":
                    break
                buf.append(text[j])
                j += 1
            lits.append("".join(buf))
            code.append(text[i:j + 1])
            i = j + 1
        else:
            code.append(c)
            i += 1
    return "".join(code), lits


def env_names_in_src():
    found = {}
    for path in tracked(SRC):
        if path.suffix not in C_LIKE or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT).as_posix()
        for lit in c_split(text)[1]:
            m = LEADING.match(lit)
            if m and m.group(0) not in NOT_ENV:
                found.setdefault(m.group(0), set()).add(rel)
    return found


def names_in_sources():
    """Every SPFY_ name in the code under spfy/; C and Rust comments skipped."""
    names = set()
    for path in tracked("spfy"):
        suffix = path.suffix.lower()
        if (suffix not in SOURCE_SUFFIXES and path.name != "CMakeLists.txt") \
                or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if suffix in C_LIKE:
            text = c_split(text)[0]
        names.update(NAME.findall(text))
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--list", action="store_true",
                    help="print every variable found in spfy/src and where")
    args = ap.parse_args()

    read = env_names_in_src()
    # `SPFY_S215_*` names a family, not a variable.
    doc = set(NAME.findall(re.sub(r"SPFY_[A-Z0-9_]*\*", "",
                                  README.read_text(encoding="utf-8"))))

    if args.list:
        for name in sorted(read):
            print(f"{name:34} {', '.join(sorted(read[name]))}")

    missing = sorted(set(read) - doc)
    stale = sorted(doc - names_in_sources() - NOT_ENV)

    rc = 0
    if missing:
        rc = 1
        print(f"{len(missing)} variable(s) read in {SRC} but not in SPFY_README.md:")
        for name in missing:
            print(f"  {name:34} {', '.join(sorted(read[name]))}")
    if stale:
        rc = 1
        print(f"{len(stale)} name(s) in SPFY_README.md that no source under spfy/ mentions:")
        for name in stale:
            print(f"  {name}")
    if rc == 0:
        print(f"ok: {len(read)} variables read in {SRC}, all in SPFY_README.md")
    return rc


if __name__ == "__main__":
    sys.exit(main())
