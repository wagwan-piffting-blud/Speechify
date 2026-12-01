#!/bin/bash
# Clean build of spfy into a SEPARATE folder (the main build is not touched), warnings counted; then the 600-sentence
# default-path identity test on the MAIN build's binary as it stands (restore_gate2.py reads it by fixed path).
#   ./spfy_scratch_build_check.sh [BUILD_DIR=/home/wags/ctmp/spfy_build_chk]
#   -> /home/wags/ctmp/s2lab/fit/spfy_scratch_build.log, spfy_scratch_build_check.txt
set -u
B=${1:-/home/wags/ctmp/spfy_build_chk}
L=/home/wags/ctmp/s2lab/fit
R=$L/spfy_scratch_build_check.txt
cd /home/wags/Documents/Speechify/spfy
BUILD_DIR=$B ./build_linux.sh clean > $L/spfy_scratch_build.log 2>&1
BUILD_DIR=$B ./build_linux.sh >> $L/spfy_scratch_build.log 2>&1
echo "clean build in $B: exit $?; warning lines: $(grep -ci 'warning' $L/spfy_scratch_build.log)" > $R
echo "main build binary: $(ls -la --time-style=+%m-%d_%H:%M /home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth | cut -c28-)" >> $R
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
/home/wags/.venvs/speechify/bin/python restore_gate2.py /home/wags/ctmp/s2lab/restore/voice/noop --n 600 2>&1 | grep -E "sentences identical|DIFFERS" | head -20 >> $R
cat $R
