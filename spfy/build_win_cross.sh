#!/usr/bin/env bash
# build_win_cross.sh - the Windows build (what build32.bat / build_sapi64.bat did under MSYS2), cross-compiled from
# Linux with Debian's mingw-w64:
#   1. i386 engine + CLIs + 32-bit SAPI DLL (spfy_sapi.dll)  -> $BUILD_DIR
#   2. 64-bit SAPI shim (spfy_sapi64.dll)                       -> $BUILD_DIR/src/sapi
#
# Setup (Debian):  sudo apt install -y mingw-w64 cmake ninja-build wine
#
# Usage:
#   ./build_win_cross.sh            # configure + build + sapi64
#   ./build_win_cross.sh configure  # configure only
#   ./build_win_cross.sh sapi64     # 64-bit SAPI shim only
#   ./build_win_cross.sh clean      # rm build dir
# Env: BUILD_DIR (default /home/wags/ctmp/spfy_build_win32), SPFY_BUILD_TYPE (Release), SPFY_STRICT_FP (ON),
#      SPFY_SKIP_SAPI64 (set to skip step 2).
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
BUILD_DIR="${BUILD_DIR:-/home/wags/ctmp/spfy_build_win32}"
BUILD_TYPE="${SPFY_BUILD_TYPE:-Release}"
STRICT_FP="${SPFY_STRICT_FP:-ON}"
GCC64=x86_64-w64-mingw32-gcc-posix

configure() {
    cmake -S "$SRC_DIR" -B "$BUILD_DIR" -G Ninja \
        -DCMAKE_TOOLCHAIN_FILE="$SRC_DIR/cmake/mingw32-cross.cmake" \
        -DCMAKE_BUILD_TYPE="$BUILD_TYPE" \
        -DSPFY_STRICT_FP="$STRICT_FP" \
        -DSPFY_BUILD_TESTS=OFF \
        -DSPFY_FE_HOSTED=ON
}

sapi64() {
    if [[ -n "${SPFY_SKIP_SAPI64:-}" ]]; then
        echo "-- sapi64: skipped, SPFY_SKIP_SAPI64 is set"
        return 0
    fi
    local out="$BUILD_DIR/src/sapi"
    mkdir -p "$out"
    "$GCC64" -shared -O2 \
        -DUNICODE -D_UNICODE -DWIN32_LEAN_AND_MEAN -DCOBJMACROS -DCINTERFACE \
        -I "$SRC_DIR/src/sapi" -I "$SRC_DIR/src/dsp" \
        -o "$out/spfy_sapi64.dll" \
        "$SRC_DIR/src/sapi/spfy_sapi64.c" \
        "$SRC_DIR/src/dsp/pitch_shift.c" \
        "$SRC_DIR/src/dsp/time_stretch.c" \
        "$SRC_DIR/src/sapi/spfy_sapi64.def" \
        -lole32 -loleaut32 -ladvapi32 -lshell32 -luuid \
        -static -static-libgcc \
        -Wl,--kill-at \
        -Wl,--out-implib,"$out/libspfy_sapi64.dll.a"
    echo "built $out/spfy_sapi64.dll"
}

case "${1:-all}" in
    clean)
        rm -rf "$BUILD_DIR"
        echo "removed $BUILD_DIR"
        ;;
    configure)
        configure
        ;;
    sapi64)
        sapi64
        ;;
    all)
        configure
        if ! cmake --build "$BUILD_DIR"; then
            echo "ERROR: cmake --build failed. spfy_synth.exe is NOT up to date -- do NOT run the parity gate" \
                 "against it: it will pass on the stale binary and prove nothing." >&2
            exit 1
        fi
        sapi64
        echo "built: $BUILD_DIR"
        ;;
    *)
        echo "usage: $0 [all|configure|sapi64|clean]" >&2
        exit 2
        ;;
esac
