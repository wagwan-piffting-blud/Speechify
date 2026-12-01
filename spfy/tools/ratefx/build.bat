@echo off
setlocal
set "MSYS_ROOT=C:\msys64"
set "PATH=%MSYS_ROOT%\mingw32\bin;%PATH%"
set "GCC=%MSYS_ROOT%\mingw32\bin\gcc.exe"
set "HERE=%~dp0"
set "SPFY=%HERE%..\.."
set "OUT_DIR=C:\tmp\ratefx\bin"
set "OBJ=%OUT_DIR%\obj"
if not exist "%OUT_DIR%" mkdir "%OUT_DIR%"
if not exist "%OBJ%" mkdir "%OBJ%"

REM Same strict-FP + warning set as spfy/CMakeLists.txt, so the --engine path
REM compiles wsola.c the way the shipped engine does.
set "CFLAGS=-std=c11 -O3 -fno-fast-math -fexcess-precision=standard -mno-fma -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wstrict-prototypes -Wmissing-prototypes -Werror"
REM The generalised walk must round like Nyquist (SSE2 doubles). On x87,
REM (long)(k * scale) truncates 169.99999... where Nyquist gets 170.
set "WALKFLAGS=-msse2 -mfpmath=sse"
set "INC=-I"%SPFY%\include" -I"%SPFY%\src\wsola" -I"%SPFY%\src\common" -I"%SPFY%\src\dsp""

> "%OUT_DIR%\build.log" 2>&1 (
    "%GCC%" %CFLAGS% %WALKFLAGS% %INC% -c "%HERE%spfy_ratefx.c" -o "%OBJ%\spfy_ratefx.o" || exit /b 1
    "%GCC%" %CFLAGS% %INC% -c "%SPFY%\src\wsola\wsola.c" -o "%OBJ%\wsola.o" || exit /b 1
    "%GCC%" %CFLAGS% %INC% -c "%SPFY%\src\wsola\wav.c" -o "%OBJ%\wav.o" || exit /b 1
    "%GCC%" %CFLAGS% %INC% -c "%SPFY%\src\common\env.c" -o "%OBJ%\env.o" || exit /b 1
    "%GCC%" %CFLAGS% %INC% -c "%SPFY%\src\dsp\time_stretch.c" -o "%OBJ%\time_stretch.o" || exit /b 1
    "%GCC%" %CFLAGS% %INC% -c "%SPFY%\src\dsp\pitch_shift.c" -o "%OBJ%\pitch_shift.o" || exit /b 1
    "%GCC%" "%OBJ%\spfy_ratefx.o" "%OBJ%\wsola.o" "%OBJ%\wav.o" "%OBJ%\env.o" "%OBJ%\time_stretch.o" "%OBJ%\pitch_shift.o" -o "%OUT_DIR%\spfy_ratefx.exe" -lm || exit /b 1
)
if errorlevel 1 (
    type "%OUT_DIR%\build.log"
    echo ERROR: spfy_ratefx build failed
    exit /b 1
)
type "%OUT_DIR%\build.log"
echo Built %OUT_DIR%\spfy_ratefx.exe
exit /b 0
