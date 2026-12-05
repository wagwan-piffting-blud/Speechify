#!/usr/bin/env bash
# Linux build of the spfy_ratefx C reference CLI; same sources and flags as
# build.bat. -m32 (gcc multilib) so the --engine path compiles wsola.c with
# x87 strict FP, as the shipped engine is built.
#   OUT_DIR=<dir> ./build.sh    (default: <system temp dir>/ratefx/bin, where train/rfx_paths.py looks)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SPFY="$(cd "$HERE/../.." && pwd)"
OUT_DIR="${OUT_DIR:-${TMPDIR:-/tmp}/ratefx/bin}"
OBJ="$OUT_DIR/obj"
mkdir -p "$OBJ"

CFLAGS=(-m32 -std=c11 -O3 -fno-fast-math -fexcess-precision=standard -mno-fma
        -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wstrict-prototypes
        -Wmissing-prototypes -Werror)
# The generalised walk must round like Nyquist (SSE2 doubles). On x87,
# (long)(k * scale) truncates 169.99999... where Nyquist gets 170.
WALKFLAGS=(-msse2 -mfpmath=sse)
INC=(-I"$SPFY/include" -I"$SPFY/src/wsola" -I"$SPFY/src/common" -I"$SPFY/src/dsp")

gcc "${CFLAGS[@]}" "${WALKFLAGS[@]}" "${INC[@]}" -c "$HERE/spfy_ratefx.c" -o "$OBJ/spfy_ratefx.o"
for src in src/wsola/wsola.c src/wsola/wav.c src/common/env.c src/dsp/time_stretch.c src/dsp/pitch_shift.c; do
    gcc "${CFLAGS[@]}" "${INC[@]}" -c "$SPFY/$src" -o "$OBJ/$(basename "${src%.c}").o"
done
gcc -m32 "$OBJ/spfy_ratefx.o" "$OBJ/wsola.o" "$OBJ/wav.o" "$OBJ/env.o" \
    "$OBJ/time_stretch.o" "$OBJ/pitch_shift.o" -o "$OUT_DIR/spfy_ratefx" -lm
echo "Built $OUT_DIR/spfy_ratefx"
