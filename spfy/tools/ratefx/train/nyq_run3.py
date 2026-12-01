"""Run spfy_rate.ny inside Audacity 3.x on a batch of WAVs (same jobs.json as nyq_run.py).

    python nyq_run3.py jobs.json [--exe "C:\\Program Files\\Audacity\\Audacity.exe"]

Plain pipe protocol, no dialog watcher (3.x's splash trips audacity_macro_runner).
Only the PID launched here is killed.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import soundfile as sf

from rfx_paths import NY, WORK  # noqa: E402

TO, FROM = r"\\.\pipe\ToSrvPipe", r"\\.\pipe\FromSrvPipe"
SESSION = Path(os.environ["LOCALAPPDATA"]) / "Audacity" / "SessionData"
STASH = WORK / "tester" / "sessiondata_backup"


def stash_new_sessions(before):
    """A killed 3.x leaves its unsaved project here and the next launch opens a recovery
    dialog; move (never delete) only the files this run created."""
    STASH.mkdir(parents=True, exist_ok=True)
    for p in SESSION.glob("*"):
        if p.name not in before:
            p.replace(STASH / p.name)
            print(f"[cleanup] moved {p.name} -> {STASH}")


def fwd(p):
    return str(p).replace("\\", "/")


def lisp_str(p):
    return '\\"' + fwd(p) + '\\"'


class Pipe:
    def __init__(self):
        self.to = open(TO, "w", encoding="utf-8")
        self.fr = open(FROM, "r", encoding="utf-8", errors="replace")

    def send(self, cmd):
        self.to.write(cmd + "\n")
        self.to.flush()
        lines = []
        while True:
            ln = self.fr.readline()
            if ln == "\n" and lines and lines[-1].startswith("BatchCommand finished"):
                break
            if ln == "":
                raise RuntimeError(f"pipe closed during {cmd[:60]}")
            lines.append(ln.rstrip("\n"))
        return "\n".join(lines)


def main():
    jobs = json.loads(Path(sys.argv[1]).read_text())
    exe = sys.argv[sys.argv.index("--exe") + 1] if "--exe" in sys.argv \
        else r"C:\Program Files\Audacity\Audacity.exe"
    if SESSION.exists() and any(SESSION.glob("*.aup3unsaved*")):
        sys.exit(f"{SESSION} holds an unsaved 3.x project: launching would open a recovery dialog")
    before = {p.name for p in SESSION.glob("*")} if SESSION.exists() else set()
    proc = subprocess.Popen([exe])
    print(f"[launch] PID {proc.pid}")
    try:
        t0 = time.time()
        # os.path.exists() would open (and so consume) mod-script-pipe's only instance.
        while "ToSrvPipe" not in os.listdir("\\\\.\\pipe\\"):
            if proc.poll() is not None or time.time() - t0 > 90:
                sys.exit("Audacity did not open its pipe")
            time.sleep(0.5)
        time.sleep(6)
        pipe = Pipe()
        print(pipe.send("Help: Command=Help")[-60:])
        for j in jobs:
            out = Path(j["out"])
            out.unlink(missing_ok=True)
            pipe.send(f'Import2: Filename="{fwd(Path(j["in"]).resolve())}"')
            # 3.x keeps the project rate on import and resamples on export.
            pipe.send(f"SetProject: Rate={sf.info(str(j['in'])).samplerate}")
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
            t1 = time.time()
            resp = pipe.send(f'NyquistPrompt: Command="{cmd}" Version=4')
            dt = time.time() - t1
            clips = pipe.send("GetInfo: Type=Clips Format=JSON")
            pipe.send(f'Export2: Filename="{fwd(out.resolve())}" NumChannels={j.get("nch", 1)}')
            pipe.send("SelectAll:")
            pipe.send("RemoveTracks:")
            print(f"{'OK ' if out.exists() else 'ERR'} {dt:6.2f}s rate={j['rate']} "
                  f"{Path(j['in']).name} -> {out.name}  [{resp.strip()[-60:]}]")
            print(f"    clips: {' '.join(clips.split())[:400]}")
    finally:
        proc.kill()
        proc.wait(timeout=10)
        time.sleep(1)
        stash_new_sessions(before)


if __name__ == "__main__":
    main()
