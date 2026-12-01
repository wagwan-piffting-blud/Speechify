#!/usr/bin/env python3
"""Pull StyleTTS2 checkpoints off a pod the moment each one is finished.

A 771 MB checkpoint takes a while to write, and scp-ing it mid-write gives a
truncated file that loads as a corrupt pickle hours later. So a file is only
fetched once its size has been IDENTICAL across the stability window -- five
seconds by default -- which is the cheap, filesystem-agnostic way to know the
writer has let go.

⭐ WHY FETCH EAGERLY AT ALL. Pod volume is rented by the hour and a training run
that saves every epoch fills it; downloading only at the end means either paying
for idle time or racing the disk. This keeps at most one checkpoint in flight
and leaves the pod free to keep writing.

⚠ ON WINDOWS this sets MSYS_NO_PATHCONV=1 and MSYS2_ARG_CONV_EXCL=* for every
ssh/scp child. Without them Git Bash rewrites `/workspace/...` into
`C:/Program Files/Git/workspace/...` and the remote path silently becomes
nonsense.

    py vb_st2fetch.py --host 154.54.102.29 --port 19711 \\
        --remote /workspace/Models/crstom --out /home/wags/ctmp/st2_crstom_ckpt

Runs until interrupted, or pass --once for a single sweep.
"""
import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# ⚠ line_buffering matters here, not just the encoding. This runs unattended
# for hours with its output redirected to a file, and Python block-buffers a
# non-tty stdout -- so a working fetcher looks like a dead one until 8 KB of
# progress has accumulated.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except (AttributeError, ValueError):
        pass

ENV = dict(os.environ, MSYS_NO_PATHCONV="1", MSYS2_ARG_CONV_EXCL="*")
LSLINE = re.compile(r"^(\d+)\s+(.+)$")


def ssh(host, port, user, cmd, timeout=120):
    r = subprocess.run(
        ["ssh", "-p", str(port), "-o", "StrictHostKeyChecking=no",
         "-o", "ConnectTimeout=20", f"{user}@{host}", cmd],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=ENV, timeout=timeout)
    return r.stdout if r.returncode == 0 else ""


def listing(host, port, user, remote, patterns):
    """{name: size} for the remote files matching any pattern."""
    pat = " -o ".join(f'-name "{p}"' for p in patterns)
    out = ssh(host, port, user,
              f'find {remote} -maxdepth 1 -type f \\( {pat} \\) '
              f'-printf "%s %f\\n" 2>/dev/null')
    got = {}
    for ln in out.splitlines():
        m = LSLINE.match(ln.strip())
        if m:
            got[m.group(2)] = int(m.group(1))
    return got


def fetch(host, port, user, remote, name, out):
    tmp = out / (name + ".part")
    r = subprocess.run(
        ["scp", "-P", str(port), "-o", "StrictHostKeyChecking=no",
         f"{user}@{host}:{remote}/{name}", str(tmp)],
        capture_output=True, text=True, env=ENV)
    if r.returncode != 0:
        if tmp.exists():
            tmp.unlink()
        return None, (r.stderr or "")[:160]
    dst = out / name
    if dst.exists():
        dst.unlink()
    tmp.rename(dst)
    return dst.stat().st_size, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--user", default="root")
    ap.add_argument("--remote", default="/workspace/Models/crstom")
    ap.add_argument("--out", required=True)
    ap.add_argument("--patterns", default="*.pth,*.t7,*.yml,*.log",
                    help="comma list; checkpoints AND the config/log that say "
                         "what produced them")
    ap.add_argument("--stable-sec", type=float, default=5.0,
                    help="a file must hold the same size this long before it "
                         "is considered finished")
    ap.add_argument("--poll-sec", type=float, default=15.0)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()

    # ⛔ THE TRAP THAT MAKES THIS LOOK BROKEN RATHER THAN WRONG. Git Bash
    # rewrites any argument that looks like a POSIX path, so
    # `--remote /workspace/Models/x` arrives as
    # `C:/Program Files/Git/workspace/Models/x`. The remote `find` then matches
    # nothing, the tool reports "nothing yet" forever, and the training run
    # looks like it is not producing checkpoints. Setting the env vars inside
    # this script is too late -- they must be set in the SHELL that launches it.
    if not a.remote.startswith("/") or "Program Files" in a.remote:
        print(f"⛔ --remote is {a.remote!r}, which is not a pod path.\n"
              f"   Git Bash converted it. Re-run with:\n"
              f"     MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' py "
              f"vb_st2fetch.py ...", file=sys.stderr)
        return 2

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pats = [p.strip() for p in a.patterns.split(",") if p.strip()]
    have = {p.name: p.stat().st_size for p in out.iterdir() if p.is_file()}
    if have:
        print(f"{len(have)} already local")

    total = 0
    while True:
        remote = listing(a.host, a.port, a.user, a.remote, pats)
        # Anything whose size differs from what is already local is a
        # candidate; the second listing decides whether it is FINISHED.
        cand = {n: s for n, s in remote.items() if have.get(n) != s}
        if not cand:
            print(f"  [{time.strftime('%H:%M:%S')}] "
                  + (f"{len(remote)} remote file(s), nothing new"
                     if remote else "nothing yet"))
        else:
            # ⚠ THE WINDOW IS MEASURED INSIDE ONE SWEEP, not across polls. An
            # earlier version recorded a size on first sighting and only
            # compared on the NEXT poll, which meant --once could never fetch
            # anything at all and a long poll interval delayed every download
            # by a whole cycle.
            print(f"  [{time.strftime('%H:%M:%S')}] {len(cand)} candidate(s), "
                  f"holding {a.stable_sec:.0f}s for a stable size")
            time.sleep(a.stable_sec)
            again = listing(a.host, a.port, a.user, a.remote, pats)
            for name, size in sorted(cand.items()):
                if again.get(name) != size:
                    print(f"    … {name} still growing "
                          f"({size / 1e6:.1f} -> "
                          f"{again.get(name, 0) / 1e6:.1f} MB), leaving it")
                    continue
                print(f"    {name} stable at {size / 1e6:.1f} MB -> fetching")
                t0 = time.time()
                got, err = fetch(a.host, a.port, a.user, a.remote, name, out)
                if err:
                    print(f"    ⛔ {err}", file=sys.stderr)
                    continue
                el = time.time() - t0
                have[name] = got
                total += 1
                print(f"    ✅ {got / 1e6:.1f} MB in {el:.0f}s "
                      f"({got / 1e6 / max(el, 1e-9):.1f} MB/s)")
        if a.once:
            break
        time.sleep(a.poll_sec)
    print(f"{total} file(s) fetched into {out}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nstopped")
