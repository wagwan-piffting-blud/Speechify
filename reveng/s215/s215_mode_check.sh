#!/bin/bash
# The 2.1.5 mode switch: a build with the learned selector folded into Speechify 2 mode (NEW) against the build
# before it (OLD). Every line must start with "same".
#   ./s215_mode_check.sh NEW_BUILD_DIR [OLD_BUILD_DIR]
set -u
NEW=$1/src/cli/spfy_synth
OLD=${2:-/home/wags/ctmp/spfy_build_linux32}/src/cli/spfy_synth
T=/home/wags/ctmp/s2lab/s215model/mode_check
R=/home/wags/ctmp/s2lab/restore/voice/all
RV="$R/tomnoaa.vin $R/tomnoaa8.vdb $R/tomnoaa.vcf"
M=/home/wags/ctmp/s2lab/s215model/tom.s215
TEXT="Here is the extended forecast for southeast Virginia. Tonight, mostly cloudy with a 40 percent chance of showers."
mkdir -p $T
cd /home/wags/Documents/Speechify
clean() { rm -f $T/a.wav $T/b.wav $T/a.txt $T/b.txt; }
same() {
    if [ ! -s $T/a.wav ] || [ ! -s $T/b.wav ]; then echo "NO AUDIO $1"
    elif cmp -s $T/a.wav $T/b.wav; then echo "same   $1"
    else echo "DIFFER $1"; fi
}
picks() {
    if [ ! -s $T/a.txt ] || [ ! -s $T/b.txt ]; then echo "NO PICKS $1"
    elif cmp -s $T/a.txt $T/b.txt; then echo "same   picks: $(wc -l < $T/b.txt) half-phones, $(grep -c -- ' -1$' $T/b.txt) left to the stock search"
    else echo "DIFFER picks, $1"; fi
}

clean
$OLD --no-update-check tom "$TEXT" $T/a.wav > /dev/null 2>&1
$NEW --no-update-check tom "$TEXT" $T/b.wav > /dev/null 2>&1
same "retail Tom, default path"

clean
$OLD --no-update-check --s2m tom "$TEXT" $T/a.wav > /dev/null 2>&1
$NEW --no-update-check --s2m tom "$TEXT" $T/b.wav > /dev/null 2>&1
same "retail Tom, 2.1.5 mode, no model file beside the voice: pin tables"

clean
SPFY_S215_MODEL=$M SPFY_S215_DUMP=$T/a.txt $OLD --no-update-check tom "$TEXT" $T/a.wav > /dev/null 2>&1
SPFY_S215_MODEL=$M SPFY_S215_DUMP=$T/b.txt $NEW --no-update-check tom "$TEXT" $T/b.wav > /dev/null 2>&1
same "retail Tom, model named by SPFY_S215_MODEL"
picks "retail Tom"

clean
SPFY_S215_MODEL=$R/tomnoaa.s215 SPFY_S215_DUMP=$T/a.txt $OLD --no-update-check $RV "$TEXT" $T/a.wav > /dev/null 2>&1
SPFY_S215_DUMP=$T/b.txt $NEW --no-update-check --s2m $RV "$TEXT" $T/b.wav > /dev/null 2>&1
same "restored Tom: 2.1.5 mode finds tomnoaa.s215 by itself"
picks "restored Tom"

clean
$OLD --no-update-check $RV "$TEXT" $T/a.wav > /dev/null 2>&1
SPFY_S215_DUMP=$T/b.txt $NEW --no-update-check $RV "$TEXT" $T/b.wav > /dev/null 2>&1
same "restored Tom, default path (model file present, mode off)"
[ -e $T/b.txt ] && echo "DIFFER the selector ran with the mode off" || echo "same   the selector did not run with the mode off"

clean
SPFY_S215_MODEL=$R/tomnoaa.s215 $OLD --no-update-check $RV "$TEXT" $T/a.wav > /dev/null 2>&1
$NEW --no-update-check $RV "\\!s2m $TEXT" $T/b.wav > /dev/null 2>&1
same "restored Tom: the one-utterance tag turns the learned selector on"
clean
