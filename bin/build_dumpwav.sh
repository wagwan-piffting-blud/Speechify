#!/bin/sh
# Rebuild bin/spfy_dumpwav.exe from Linux with mingw-w64 (i686). MUST be 32-bit: the client LoadLibrary's the 32-bit
# SWItts.dll that ships beside it. Run it through bin/spfy_dumpwav (wine wrapper).
#   OUT=/some/path.exe ./build_dumpwav.sh   (default: bin/spfy_dumpwav.exe)
set -e
D="$(cd "$(dirname "$0")" && pwd)"
OUT="${OUT:-$D/spfy_dumpwav.exe}"
i686-w64-mingw32-gcc -O2 -Wall -municode -o "$OUT" "$D/spfy_dumpwav.c" -lws2_32 -static -static-libgcc
echo "[done] $OUT rebuilt"
