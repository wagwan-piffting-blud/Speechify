#!/bin/bash
# The texts the user judges, rendered on a built Tom voice with a model for it (and optional experiment settings):
# the Doppler radar sentence, the NWS warning, the Sioux Falls text. Then the units of the words under watch.
#   ./c_cases.sh NAME VOICE_DIR MODEL.s215 [VAR=VALUE ...]
#   -> /home/wags/ctmp/s2lab/archive/notes_1129/cases/NAME/tom/{radar_sentence,mlb_20081103110423_NWS_Warning,cem}.wav + word tables
set -u
NAME=$1
V=$2
M=$3
shift 3
for a in "$@"; do export "$a"; done
S=/home/wags/ctmp/s2lab
O=$S/archive/notes_1129/cases/$NAME/tom
P=/home/wags/.venvs/speechify/bin/python
SY=/home/wags/ctmp/spfy_build_chk/src/cli/spfy_synth
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data S215_ACOUSTIC=$V/acoustic.npy
cd /home/wags/Documents/Speechify
for t in $S/archive/notes_1129/radar_sentence.txt /mnt/d/__crs/wayback_by_speaker/tom/mlb_20081103110423_NWS_Warning.txt demos/text/cem.txt; do
    $P reveng/s215/word_pitch.py $SY $O $t $V/tomnoaa.vin $V/tomnoaa16.vdb $V/tomnoaa.vcf --model $M --words zzz > /dev/null 2>&1
done
cd reveng/s215
echo "== $NAME $*"
grep -E "^ +[0-9]+ (doppler|radar|indicated) " $O/radar_sentence.words.txt | cut -c1-70,150-260
grep -E "^ +[0-9]+ (dakota|agency|interstate|immediately|boiled) " $O/cem.words.txt | cut -c1-70,150-260
