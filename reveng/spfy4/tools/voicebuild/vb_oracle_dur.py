#!/usr/bin/env python3
"""Ask the REAL 3.0.5 engine what it does with a 0xFFFF dur_like.

Six renders came out at exactly `normal length + 65,535 ms`, and
`spfy_dump_voice --index jill.vin` shows 31 units carrying `dur_like` >=
60,000. So the vendor VIN really does hold those values. The open question is
entirely about behaviour: does real Speechify clamp them, skip those units, or
never select them at all?

That question has an oracle. `bin/Speechify.exe` IS the 3.0.5 engine, and
`bin/spfy_dumpwav.exe` renders through it. Both engines get the same text and
the same voice, and the answer is a duration -- no ASR, no channel, nothing to
interpret.

⚠ The server reads its voice ONCE at startup, from config/SWIttsConfig.xml.
This tool refuses to run rather than edit that file: a half-finished edit to
the user's live config is a worse outcome than a failed test.

    python vb_oracle_dur.py
    python vb_oracle_dur.py --text "Say booties again."
"""
import argparse
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))

from paths import BUILD, REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BIN = REPO / "bin"
SERVER = BIN / "Speechify.exe"
DUMPWAV = BIN / "spfy_dumpwav.exe"
CONFIG = REPO / "config" / "SWIttsConfig.xml"
SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"
PORT = 5555

# The four that reproduce, plus controls. The controls matter: if the oracle
# also differs on ordinary words then the test is measuring something else.
CASES = [
    ("runaway", "Say laverdiere again."),
    ("runaway", "Say booties again."),
    ("runaway", "Say dirtyer again."),
    ("runaway", "Say verdyer again."),
    ("control", "Say measure again."),
    ("control", "Say water again."),
    ("control", "The national weather service has issued a warning."),
]


def port_open(port):
    with socket.socket() as s:
        s.settimeout(0.25)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wav_ms(path):
    try:
        with wave.open(str(path)) as w:
            return round(1000.0 * w.getnframes() / float(w.getframerate()), 1)
    except (wave.Error, EOFError, FileNotFoundError):
        return None


def configured_voice():
    txt = CONFIG.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'name="tts\.voice\.name">\s*<value>\s*([A-Za-z0-9_]+)',
                  txt)
    return m.group(1) if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", action="append", default=None)
    ap.add_argument("--voice", default="jill")
    a = ap.parse_args()

    for p in (SERVER, DUMPWAV, SYNTH, CONFIG):
        if not p.exists():
            print(f"missing {p}", file=sys.stderr)
            return 1

    have = configured_voice()
    if have != a.voice:
        print(f"refusing: SWIttsConfig.xml is set to '{have}', not "
              f"'{a.voice}'. The server reads it once at startup; edit it by "
              f"hand and restart, rather than having this tool rewrite your "
              f"live config.", file=sys.stderr)
        return 2

    cases = ([("given", t) for t in a.text] if a.text else CASES)
    tmp = Path(tempfile.mkdtemp(prefix="vb_oracle_"))

    proc = None
    if port_open(PORT):
        print(f"server already listening on {PORT}; using it")
    else:
        log = tmp / "server.log"
        fh = log.open("wb")
        print(f"starting {SERVER.name} (voice={have}) ...")
        # Output goes to a FILE. The server is long-lived and a full pipe
        # buffer deadlocks it.
        proc = subprocess.Popen([str(SERVER)], cwd=str(BIN),
                                stdout=fh, stderr=fh)
        t0 = time.time()
        while time.time() - t0 < 30:
            if port_open(PORT):
                break
            if proc.poll() is not None:
                print(f"server exited; see {log}", file=sys.stderr)
                return 1
            time.sleep(0.1)
        else:
            proc.terminate()
            print(f"server never opened {PORT}; see {log}", file=sys.stderr)
            return 1
        print(f"  up in {time.time()-t0:.1f}s")

    vd = REPO / "en-US" / a.voice
    vin, vdb, vcf = (vd / f"{a.voice}.vin", vd / f"{a.voice}8.vdb",
                     vd / f"{a.voice}.vcf")

    print(f"\n  {'kind':8s} {'engine ms':>10s} {'spfy ms':>10s} "
          f"{'delta':>10s}   {'bytes':<26s} text")
    rows = []
    try:
        for i, (kind, text) in enumerate(cases):
            tf = tmp / f"t{i}.txt"
            tf.write_text(text, encoding="utf-8")
            eng_wav = tmp / f"e{i}.wav"
            our_wav = tmp / f"s{i}.wav"
            subprocess.run([str(DUMPWAV), "-f", str(tf), str(eng_wav)],
                           cwd=str(REPO), capture_output=True, text=True,
                           timeout=300)
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("SPFY_")}
            subprocess.run([str(SYNTH), str(vin), str(vdb), str(vcf),
                            "-f", str(tf), str(our_wav)],
                           capture_output=True, text=True, env=env,
                           timeout=300)
            e, s = wav_ms(eng_wav), wav_ms(our_wav)
            d = (s - e) if (e is not None and s is not None) else None
            # Equal duration is not equal audio. The project's standard is
            # byte identity, so report that and where it first breaks.
            eb = eng_wav.read_bytes() if eng_wav.is_file() else b""
            sb = our_wav.read_bytes() if our_wav.is_file() else b""
            if eb and eb == sb:
                bmark = "BYTE-IDENTICAL"
            elif eb and sb:
                # Skip the 44-byte header: when the lengths differ the header
                # differs too, and reporting that as "sample 0" hides where
                # the AUDIO actually parts company.
                ea, sa = eb[44:], sb[44:]
                k = next((j for j in range(min(len(ea), len(sa)))
                          if ea[j] != sa[j]), min(len(ea), len(sa)))
                bmark = (f"audio same to {k//2} smp "
                         f"({k/16000.0*1000:.0f} ms)")
            else:
                bmark = "missing"
            rows.append((kind, text, e, s, d, bmark))
            print(f"  {kind:8s} {e if e is not None else '-':>10} "
                  f"{s if s is not None else '-':>10} "
                  f"{d if d is not None else '-':>10}   "
                  f"{bmark:<26s} {text}")
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    run = [r for r in rows if r[0] == "runaway" and r[4] is not None]
    ctl = [r for r in rows if r[0] == "control" and r[4] is not None]
    print("\nVERDICT")
    if not run:
        print("  no runaway case produced two comparable renders")
        return 1
    if ctl and max(abs(r[4]) for r in ctl) > 5.0:
        print(f"  ⚠ controls already differ by up to "
              f"{max(abs(r[4]) for r in ctl):.1f} ms, so this test is not "
              f"isolating the dur_like case. Fix that first.")
        return 1
    if all(abs(r[4]) < 5.0 for r in run):
        print("  the engine ALSO emits the long render -- 0xFFFF is faithful "
              "behaviour and must NOT be clamped.")
    elif all(r[4] > 60000 for r in run):
        print("  the engine does NOT emit it. We are ~65,535 ms longer, so "
              "real Speechify clamps, skips or never selects those units.")
        print("  -> find the guard, add it, then re-run the parity gate.")
    else:
        print("  mixed. Read the rows above before concluding anything.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
