@echo off
REM Build the join-cost C tools. 64-bit: the table can exceed 2 GB of
REM working set on a 3.1M-unit voice.
setlocal
set GCC=C:\msys64\mingw64\bin\gcc.exe
if not exist "%GCC%" set GCC=C:\msys64\mingw32\bin\gcc.exe
if not exist "%GCC%" (
    echo no mingw gcc found
    exit /b 1
)
REM The mingw runtime DLLs live beside gcc; without this on PATH the exe
REM builds fine and then fails to start.
for %%D in ("%GCC%") do set "GCCDIR=%%~dpD"
set "PATH=%GCCDIR%;%PATH%"

"%GCC%" -O2 -Wall -Wextra -o "%~dp0vb_hash_pack.exe" "%~dp0vb_hash_pack.c" -lm
if errorlevel 1 exit /b 1
echo built %~dp0vb_hash_pack.exe

REM -fopenmp: the per-right-unit loop is independent, so this is the whole
REM machine instead of one core of it. Guarded by #ifdef _OPENMP in the source.
"%GCC%" -O2 -Wall -Wextra -fopenmp -o "%~dp0vb_hash_cost.exe" ^
    "%~dp0vb_hash_cost.c" -lm
if errorlevel 1 exit /b 1
echo built %~dp0vb_hash_cost.exe

echo run with: set PATH=%GCCDIR%;%%PATH%%
