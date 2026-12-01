#!/bin/bash
# Donna (uncut CrysMara) saying one text three ways, for listening: stock selection, the learned 2.1.5 selector
# at 8 kHz, and the learned selector at 16 kHz.
#   ./donna_listen.sh NAME "text" [BUILD_DIR]
# -> /home/wags/ctmp/s2lab/listen_holes/donna/NAME_{stock,s215}_8k.wav, NAME_s215_16k.wav, NAME_picks.txt
set -u
NAME=$1
TEXT=$2
B=${3:-/home/wags/ctmp/spfy_build_s215opt}/src/cli/spfy_synth
V=/home/wags/ctmp/s2lab/donna/voice
O=/home/wags/ctmp/s2lab/listen_holes/donna
mkdir -p $O
rm -f $O/${NAME}_picks.txt
cd /home/wags/Documents/Speechify
$B --no-update-check $V/crysmara.vin $V/crysmara8.vdb $V/crysmara.vcf "$TEXT" $O/${NAME}_stock_8k.wav 2>&1 | tail -n 1
S=$(date +%s.%N)
SPFY_S215_DUMP=$O/${NAME}_picks.txt $B --no-update-check --s2m $V/crysmara.vin $V/crysmara8.vdb $V/crysmara.vcf "$TEXT" $O/${NAME}_s215_8k.wav 2>&1 | tail -n 1
E=$(date +%s.%N)
$B --no-update-check --s2m $V/crysmara.vin $V/crysmara16.vdb $V/crysmara.vcf "$TEXT" $O/${NAME}_s215_16k.wav 2>&1 | tail -n 1
echo "learned selector: $(wc -l < $O/${NAME}_picks.txt) half-phones, $(grep -c -- ' -1$' $O/${NAME}_picks.txt) left to the stock search, $(echo "$E - $S" | bc) s"
cmp -s $O/${NAME}_stock_8k.wav $O/${NAME}_s215_8k.wav && echo "WARNING: the two 8 kHz files are identical"
ls -la $O | grep " ${NAME}_"
