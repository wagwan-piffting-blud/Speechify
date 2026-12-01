"""Run spfy_rate.ny inside Audacity 2.4.2 on a batch of WAVs.

    python nyq_run.py jobs.json

jobs.json: [{"in": "...wav", "out": "...wav", "rate": 50, "guard": 0,
             "plan": "...plan" or null}, ...]

One Audacity session for the whole batch; the plugin is loaded through the
Nyquist Prompt so it needs no plugin registration. Only the PID this script
launched is ever killed.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, r"/home/wags/Documents")
import audacity_macro_runner as amr  # noqa: E402

from rfx_paths import NY  # noqa: E402


def fwd(p):
    """Audacity's command parser treats backslash as an escape (\\n, \\t ...)."""
    return str(p).replace("\\", "/")


def lisp_str(p):
    return '\\"' + str(p).replace("\\", "/") + '\\"'


def main():
    jobs = json.loads(Path(sys.argv[1]).read_text())
    import threading
    import psutil
    exe = sys.argv[sys.argv.index("--exe") + 1] if "--exe" in sys.argv else amr.AUDACITY_EXE
    # amr's liveness checks call audacity_pids() with the 2.4.2 image name baked in.
    _pids = amr.audacity_pids
    amr.audacity_pids = lambda exe_path=exe: _pids(exe_path)
    # --attach <pid>: use an instance this session already started (3.x re-spawns itself at
    # launch, so the launcher's PID dies); it is left running.
    attached = "--attach" in sys.argv
    if attached:
        proc = psutil.Process(int(sys.argv[sys.argv.index("--attach") + 1]))
    else:
        proc = amr.launch_audacity(exe_path=exe, autosave="move")
    if proc is None:
        sys.exit("an Audacity instance already owns the pipe; not touching it")
    results = []
    peak = {"rss": 0}
    stop = threading.Event()

    def sample():
        p = psutil.Process(proc.pid)
        while not stop.is_set():
            try:
                peak["rss"] = max(peak["rss"], p.memory_info().rss)
            except psutil.Error:
                return
            time.sleep(0.25)

    threading.Thread(target=sample, daemon=True).start()
    try:
        with amr.AudacityPipe(timeout=30, command_timeout=900) as pipe:
            for j in jobs:
                out = Path(j["out"])
                out.unlink(missing_ok=True)
                peak["rss"] = 0
                pipe.send(f'Import2: Filename="{fwd(Path(j["in"]).resolve())}"')
                pipe.send("SelectAll:")
                plan = f"(setf *rfx-plan-path* {lisp_str(j['plan'])})" if j.get("plan") \
                    else "(setf *rfx-plan-path* nil)"
                dbg = out.with_suffix(".err.txt")
                dbg.unlink(missing_ok=True)
                cmd = (f"(setf rate {j['rate']})(setf guard {j['guard']}){plan}"
                       f"(setf source {j.get('source', 0)})(setf cutoff {j.get('cutoff', 150)})"
                       f"(setf *rfx-debug-path* {lisp_str(dbg)})"
                       f"(setf *rfx-debug-fp* (open *rfx-debug-path* :direction :output))"
                       f"(setf *error-output* *rfx-debug-fp*)"
                       f"(if (errset (load {lisp_str(NY)}) t) *rfx-result* "
                       f"(progn (close *rfx-debug-fp*) (setf *rfx-debug-fp* nil) *track*))")
                t0 = time.time()
                resp = pipe.send(f'NyquistPrompt: Command="{cmd}" Version=4')
                dt = time.time() - t0
                info = pipe.send("GetInfo: Type=Clips Format=JSONlist")
                print(f"    clips after effect: {' '.join(info.split())[:300]}")
                pipe.send(f'Export2: Filename="{fwd(out.resolve())}" NumChannels={j.get("nch", 1)}')
                pipe.send("SelectAll:")
                pipe.send("RemoveTracks:")
                ok = out.exists()
                results.append({**j, "secs": round(dt, 2), "ok": ok, "resp": resp[-200:],
                                "peak_rss_mb": round(peak["rss"] / 2**20)})
                print(f"{'OK ' if ok else 'ERR'} {dt:6.2f}s {peak['rss'] / 2**20:6.0f}MB "
                      f"rate={j['rate']} guard={j['guard']} "
                      f"{Path(j['in']).name} -> {out.name}  [{resp.strip()[-80:]}]")
    finally:
        stop.set()
        if not attached:
            try:
                proc.kill()
                proc.wait(timeout=10)
            except Exception as exc:
                print(f"[warn] kill PID {proc.pid}: {exc}")
            amr.cleanup_session_autosaves()
    Path(sys.argv[1]).with_suffix(".results.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
