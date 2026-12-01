#!/usr/bin/env bash
# Builds sapi_say32.exe and sapi_say64.exe (SAPI 5 test clients for wine) from sapi_say.c.
set -euo pipefail
cd "$(dirname "$0")"
FLAGS=(-municode -O2 -Wall -Wextra -static)
LIBS=(-lole32 -luuid)
i686-w64-mingw32-gcc-posix "${FLAGS[@]}" -o sapi_say32.exe sapi_say.c "${LIBS[@]}"
x86_64-w64-mingw32-gcc-posix "${FLAGS[@]}" -o sapi_say64.exe sapi_say.c "${LIBS[@]}"
echo "built sapi_say32.exe sapi_say64.exe"
