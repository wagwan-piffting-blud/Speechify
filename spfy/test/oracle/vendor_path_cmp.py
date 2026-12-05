"""Vendor traceback (diag tag 6215 lines in a log slice) vs spfy's picks (SPFY_UID_DUMP ndjson): first divergence.
  python vendor_path_cmp.py VENDOR_LOG_SLICE SPFY.ndjson"""
import json
import re
import sys


def vendor_path(p):
    out = []
    for ln in open(p, encoding="latin-1"):
        if "|6215|" not in ln:
            continue
        m = re.search(r"\|6215\|Unit (\d+):(\d+), slices (\d+):(\d+)", ln)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out.extend(range(a, b + 1))
            continue
        m = re.search(r"\|6215\|Unit (\d+), slice (\d+)", ln)
        if m:
            out.append(int(m.group(1)))
    return out


def main():
    v = vendor_path(sys.argv[1])
    ev = [json.loads(ln) for ln in open(sys.argv[2])]
    s = [e["uid"] for e in sorted((e for e in ev if e["t"] == "pick"), key=lambda e: (e["phrase"], e["slot"]))]
    print(f"vendor {len(v)} units, spfy {len(s)} units")
    n = min(len(v), len(s))
    d = next((i for i in range(n) if v[i] != s[i]), None)
    if d is None and len(v) == len(s):
        print("IDENTICAL paths")
        return
    d = n if d is None else d
    print(f"first divergence at {d}: vendor {v[max(0, d - 3):d + 6]}  spfy {s[max(0, d - 3):d + 6]}")


if __name__ == "__main__":
    main()
