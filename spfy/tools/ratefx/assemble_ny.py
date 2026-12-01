"""Assemble spfy_rate.ny = header + generated model + core + entry form.

    python assemble_ny.py [--model rfx_model.lsp] [--out spfy_rate.ny]

Checks paren balance per top-level form (outside strings and ; comments)
so a slip is reported with a line number instead of as an Audacity error.
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

HEADER = """;nyquist plug-in
;version 4
;type process
;name "Speechify Rate"
;action "Time-scaling the way Speechify does..."
;author "spfy"
;release "1.1.0"
;copyright "Part of the spfy project"

;; Slows down or speeds up speech the way the Speechify 3.0.5 engine applies
;; \\!rpN: SWIttsWsola's time-scaled WSOLA, with stops and affricates left at
;; their natural length when slowing down. Works on any sample rate and any
;; selection length. Source: spfy/tools/ratefx/ (generated -- edit
;; spfy_rate_core.lsp and re-run assemble_ny.py, not this file).

;control rate "Speaking rate" int "% of normal (Speechify \\\\!rp)" 75 33 300
;control guard "Stops and affricates" choice "Kept at natural length (Speechify),Stretched with everything else" 0
;control source "Source voice" choice "Speechify Tom,RealSpeak Tom,ScanSoft Tom,Other (bass cut below)" 0
;control cutoff "Other: the source's bass cut" int "Hz (0 = none)" 150 0 400
"""

ENTRY = "\n(setf *rfx-result* (rfx-main *track* rate guard source cutoff))\n"


def check_parens(src, name):
    depth, line, in_str, in_cmt, esc = 0, 1, False, False, False
    form_start = None
    for ch in src:
        if ch == "\n":
            line += 1
            in_cmt = False
            continue
        if in_cmt:
            continue
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == ";":
            in_cmt = True
        elif ch == '"':
            in_str = True
        elif ch == "(":
            if depth == 0:
                form_start = line
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                sys.exit(f"{name}:{line}: unbalanced ')'")
    if depth != 0 or in_str:
        sys.exit(f"{name}: form starting at line {form_start} is not closed "
                 f"(depth {depth}, in_string={in_str})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(HERE / "rfx_model.lsp"))
    ap.add_argument("--out", default=str(HERE / "spfy_rate.ny"))
    a = ap.parse_args()
    model = Path(a.model).read_text(encoding="ascii")
    core = (HERE / "spfy_rate_core.lsp").read_text(encoding="ascii")
    check_parens(model, "rfx_model.lsp")
    check_parens(core, "spfy_rate_core.lsp")
    out = HEADER + "\n" + model + "\n" + core + ENTRY
    Path(a.out).write_text(out, encoding="ascii", newline="\n")
    print(f"wrote {a.out}: {len(out)} bytes")


if __name__ == "__main__":
    main()
