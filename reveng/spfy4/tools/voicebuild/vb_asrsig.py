#!/usr/bin/env python3
"""Is a WER difference between two arms real, or is it 60 lines of noise?

`vb_asrcheck.py` prints a MEDIAN per arm. A median moving 6.7% -> 5.7% is one
number moving one notch and says nothing on its own about whether the change
helped: the arms are measured on the SAME 60 lines, so the comparison that
carries information is the PAIRED one -- on how many lines did the arm improve,
on how many did it get worse, and could that split have come from a coin.

Exact two-sided sign test on the lines where the two arms DIFFER. Ties carry no
information about direction and are excluded, which is the whole point of the
test; the tie count is reported because a "significant" result from 4
non-tied lines out of 60 is not a result.

⚠ THE ARMS MUST COME FROM ONE vb_asrcheck RUN. Two runs render into different
directories and, worse, vb_asrcheck REUSES wavs already present in its output
dir -- pairing across runs can silently compare an arm against a stale render
of itself.

    python vb_asrsig.py /home/wags/ctmp/.../bh3241jf4.output --base donnaslim
"""
import argparse
import math
import re
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROW = re.compile(r"^\s{4,}(\S+)\s+(\d+\.\d)%\s+(\d+\.\d)%")
HEAD = re.compile(r"^\s{0,3}(\d+)\s+TEXT")


def parse(path):
    """{voice: {line_no: wer_vs_raw}}"""
    out, cur = {}, None
    for line in open(path, encoding="utf-8", errors="replace"):
        h = HEAD.match(line)
        if h:
            cur = int(h.group(1))
            continue
        m = ROW.match(line)
        if m and cur is not None:
            out.setdefault(m.group(1), {})[cur] = float(m.group(2))
    return out


def sign_test(a, b):
    """Exact two-sided binomial test on wins vs losses."""
    n = a + b
    if n == 0:
        return 1.0
    k = min(a, b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2.0 ** n)
    return min(1.0, 2.0 * tail)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output", help="a vb_asrcheck stdout capture")
    ap.add_argument("--base", default=None,
                    help="arm to compare the others against "
                         "(default: the second arm listed)")
    a = ap.parse_args()

    d = parse(a.output)
    if not d:
        print("no per-line rows found -- is this a vb_asrcheck capture?")
        return 2
    voices = list(d)
    base = a.base or (voices[1] if len(voices) > 1 else voices[0])
    if base not in d:
        print(f"{base} not in {', '.join(voices)}")
        return 2

    print(f"paired sign test against {base}\n")
    print(f"{'arm':<16s}{'n':>5s}{'better':>8s}{'worse':>7s}{'tied':>6s}"
          f"{'median d':>10s}{'p':>9s}")
    print("-" * 61)
    for v in voices:
        if v == base:
            continue
        common = sorted(set(d[v]) & set(d[base]))
        if not common:
            continue
        diffs = [d[v][i] - d[base][i] for i in common]
        better = sum(1 for x in diffs if x < 0)
        worse = sum(1 for x in diffs if x > 0)
        tied = sum(1 for x in diffs if x == 0)
        med = sorted(diffs)[len(diffs) // 2]
        p = sign_test(better, worse)
        print(f"{v:<16s}{len(common):>5d}{better:>8d}{worse:>7d}{tied:>6d}"
              f"{med:>+9.1f} {p:>8.3f}")
    print("\nbetter = lower WER than the base on that line. "
          "d is per-line WER difference,\npercentage points. "
          "p is an exact two-sided sign test on better vs worse.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
