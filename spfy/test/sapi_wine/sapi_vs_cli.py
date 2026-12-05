"""SAPI (wine + spfy_sapi.dll / spfy_sapi64.dll, via sapi_say32.exe / sapi_say64.exe) vs the Linux CLI, PCM bytes
compared, one case per language plus Speechify 2 mode at 16 kHz.
  python sapi_vs_cli.py [--bits 32|64]

One-time setup (2026-11-22 recipe). A fresh prefix links its Documents to ~/Documents, so the DLL's scan of
Documents\\Speechify sees this repo's en-US/es-MX/fr-CA folders:
  export WINEPREFIX=/home/wags/ctmp/wine_sapi_test; wineboot -i
  ./build.sh
  mkdir -p $WINEPREFIX/drive_c/spfy_test
  cp <win build>/src/sapi/spfy_sapi.dll <win build>/src/sapi/spfy_sapi64.dll <win build>/src/cli/spfy_synth.exe \\
     $WINEPREFIX/drive_c/spfy_test/
  (cd $WINEPREFIX/drive_c/spfy_test && wine regsvr32 /s spfy_sapi.dll)
The 64-bit shim runs the spfy_synth.exe beside it, as in an install. Wine's SpStream has no BindToFile, so
sapi_say writes through its own ISpStreamFormat."""
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SYNTH = os.environ.get("SPFY_SYNTH", "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
BITS = sys.argv[sys.argv.index("--bits") + 1] if "--bits" in sys.argv else "32"

CASES = [
    ("tom", "en-US", "This is a radar indicated threat.", 0, 8000),
    ("jill", "en-US", "Severe thunderstorms are possible this afternoon.", 0, 8000),
    ("crysmara", "en-US", "Mostly cloudy, with a chance of showers.", 0, 8000),
    ("javier", "es-MX", "El Servicio Meteorológico Nacional ha emitido un aviso de tormenta.", 0, 8000),
    ("paulina", "es-MX", "Mañana habrá lluvias por la tarde en la ciudad.", 0, 8000),
    ("felix", "fr-CA", "Environnement Canada a émis un avertissement de pluie verglaçante.", 0, 8000),
    ("crysmara", "en-US", "Mostly cloudy, with a chance of showers.", 1, 16000),
    ("tomnoaa", "en-US", "This is a radar indicated threat.", 1, 16000),
    ("tom", "en-US", "Expect a \\![0pR.1mIt] for the storm today.", 0, 8000),
    ("tomnoaa", "en-US", "The National Weather Service in \\![l1u0iv2Il], has issued a warning.", 1, 16000),
]


def pcm(path):
    b = Path(path).read_bytes()
    p = 12
    rate = None
    while p + 8 <= len(b):
        cid, n = b[p:p + 4], struct.unpack_from("<I", b, p + 4)[0]
        if cid == b"fmt ":
            rate = struct.unpack_from("<I", b, p + 12)[0]
        if cid == b"data":
            return rate, b[p + 8:p + 8 + n]
        p += 8 + n + (n & 1)
    return rate, b""


def main():
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["WINEDEBUG"] = "-all"
    # a voice without its Speechify 2 model must fail the case, not wait on the shim's message box
    env["SPFY_SAPI_NO_MSGBOX"] = "1"
    ok = 0
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for i, (voice, lang, text, s2m, rate) in enumerate(CASES):
            e = {**env, "SPFY_2_MODE": str(s2m)}
            sw, cw = td / f"s{i}.wav", td / f"c{i}.wav"
            r = subprocess.run(["wine", str(HERE / f"sapi_say{BITS}.exe"), f"Speechify_{voice}", str(sw), str(rate), text],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=e, timeout=300)
            tf = td / f"t{i}.txt"
            tf.write_text(text, encoding="utf-8")
            args = [SYNTH, "-s", "--no-update-check", "-f", str(tf), f"{lang}/{voice}", str(cw)]
            args += ["--s2m", "--16k"] if s2m else ["--no-s2m"]
            subprocess.run(args, capture_output=True, cwd=REPO, env=e)
            if not sw.exists() or not cw.exists():
                print(f"[{i}] {voice:9s} s2m={s2m} FAILED: sapi rc={r.returncode} {r.stderr.strip()[-200:]}")
                continue
            (sr, sp), (cr, cp) = pcm(sw), pcm(cw)
            same = sp == cp and sr == cr
            ok += same
            print(f"[{i}] {voice:9s} {lang} s2m={s2m}  sapi {sr} Hz {len(sp) // 2:6d} smp | cli {cr} Hz {len(cp) // 2:6d} smp"
                  f"  {'IDENTICAL' if same else 'DIFFER'}")
    print(f"{ok}/{len(CASES)} identical ({BITS}-bit SAPI path)")


if __name__ == "__main__":
    main()
