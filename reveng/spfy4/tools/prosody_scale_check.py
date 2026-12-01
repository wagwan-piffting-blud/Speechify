"""AT-SCALE check of the prosody stage's contour timeline.

The timeline is built by prosody_slot_out_dur(), a mirror of the concat
loop's emission rules. A mirror can drift, so the synth asserts at the end of
every phrase that the walk closed exactly on contour.total and warns if not.
This runs the stage over the whole audit corpus and fails on any warning.

Six hand-picked phrases are not enough coverage for a rule set that includes
run-batching, partial-anchor overshoot, silence sentinels and record-get
failures — the previous round of this work passed on one phrase and shipped
two bugs.

    python prosody_scale_check.py [--limit N] [--workers N]
"""
import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
CORPUS = Path(r"/home/wags/Documents/Speechify/spfy/test/oracle/corpus.jsonl")

# NB: the log line contains an em-dash that does not survive the subprocess
# pipe's encoding on this host — match around it, not through it.
RE_ON = re.compile(r"prosody: ON.{0,6}total (\d+) smp, (\d+) accent")
RE_CLOSED = re.compile(r"prosody: timeline (\d+) smp closed exactly; "
                       r"(\d+) smp real output \(([-\d.]+)% OLA")
RE_DRIFT = re.compile(r"prosody: timeline walk ended at")


def load_texts(limit):
    out = []
    with open(CORPUS, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            t = d.get("text") or d.get("sentence") or d.get("input")
            if t:
                out.append((d.get("id", f"n{len(out)}"), t))
            if limit and len(out) >= limit:
                break
    return out


def run_one(item):
    pid, text = item
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_PROSODY")]:
        env.pop(k, None)
    env["SPFY_PROSODY_STAGE"] = "1"
    env["SPFY_PROSODY_PM"] = str(TOM / "tom8")
    env["SPFY_VERBOSE"] = "1"
    fd, wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        r = subprocess.run([str(EXE), str(TOM / "tom.vin"),
                            str(TOM / "tom8.vdb"), str(TOM / "tom.vcf"),
                            text, wav],
                           capture_output=True, text=True, env=env)
        log = r.stdout + r.stderr
        return {
            "id": pid,
            "rc": r.returncode,
            "n_on": len(RE_ON.findall(log)),
            "closed": [(int(a), int(b), float(c))
                       for a, b, c in RE_CLOSED.findall(log)],
            "drift": bool(RE_DRIFT.search(log)),
            "accents": sum(int(m[1]) for m in RE_ON.findall(log)),
        }
    finally:
        Path(wav).unlink(missing_ok=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()

    if not EXE.exists():
        raise SystemExit(f"no synth binary at {EXE}")
    items = load_texts(args.limit)
    print(f"{len(items)} corpus entries, {args.workers} workers")

    bad, n_phr, n_acc, ola = [], 0, 0, []
    with concurrent.futures.ThreadPoolExecutor(args.workers) as ex:
        for res in ex.map(run_one, items):
            if res["rc"] != 0 or res["drift"] or res["n_on"] == 0 \
                    or len(res["closed"]) != res["n_on"]:
                bad.append(res)
            n_phr += res["n_on"]
            n_acc += res["accents"]
            ola.extend(c[2] for c in res["closed"])

    print()
    print(f"corpus entries      : {len(items)}")
    print(f"phrases with stage  : {n_phr}")
    print(f"accents placed      : {n_acc}")
    if ola:
        ola.sort()
        print(f"OLA overlap         : min {ola[0]:.2f}%  "
              f"median {ola[len(ola)//2]:.2f}%  max {ola[-1]:.2f}%")
    print()
    if bad:
        print(f"{len(bad)} ENTRY/ENTRIES FAILED:")
        for b in bad[:20]:
            why = ("drift warning" if b["drift"] else
                   f"rc={b['rc']}" if b["rc"] else
                   "stage never enabled" if not b["n_on"] else
                   f"{b['n_on']} phrases but {len(b['closed'])} closed")
            print(f"   {b['id']}: {why}")
        return 1
    print("ALL PASS - every phrase's timeline closed exactly on contour.total")
    return 0


if __name__ == "__main__":
    sys.exit(main())
