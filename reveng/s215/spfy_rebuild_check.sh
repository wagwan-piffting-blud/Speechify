#!/bin/bash
# Clean build of spfy, then proof that the default path did not move: 600 NOAA sentences on retail Tom (through the
# byte-identical no-op voice folder) against renders cached from the build before. Result in spfy_rebuild_check.txt.
set -u
L=/home/wags/ctmp/s2lab/fit
cd /home/wags/Documents/Speechify/spfy
./build_linux.sh clean > $L/spfy_build.log 2>&1
./build_linux.sh >> $L/spfy_build.log 2>&1
echo "build exit $?; warnings: $(grep -c 'warning' $L/spfy_build.log)" > $L/spfy_rebuild_check.txt
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
/home/wags/.venvs/speechify/bin/python restore_gate2.py /home/wags/ctmp/s2lab/restore/voice/noop --n 600 2>&1 | grep -E "sentences identical|DIFFERS" | head -20 >> $L/spfy_rebuild_check.txt
echo done
