#!/bin/bash
# The words the user flagged, rendered under an experiment setting and set against the real recordings.
#   ./case_check.sh NAME [VAR=VALUE ...]      (NAME "installed" with no variables = the installed models)
#   -> /home/wags/ctmp/s2lab/archive/notes_1129/cases/NAME/{tom,donna}/*.wav + words tables; summary printed
set -u
NAME=$1
shift
for a in "$@"; do export "$a"; done
S=/home/wags/ctmp/s2lab
N=$S/archive/notes_1129
O=$N/cases/$NAME
P=/home/wags/.venvs/speechify/bin/python
SY=/home/wags/ctmp/spfy_build_chk/src/cli/spfy_synth
Y=$N/yt/ref
cd /home/wags/Documents/Speechify/reveng/s215
TM=$S/clip_pitch/tom_w2s/_map.json
DM=$S/clip_pitch/donna_w3as_clean/_map.json
# TOM_MODEL=FILE.s215 / DONNA_MODEL=FILE.s215 among the variables: that model instead of the installed one
TV=$S/restore_b/voice/all
DV=$S/donna/voice
TA="tomnoaa --16k"
DA="crysmara --16k"
[ -n "${TOM_MODEL:-}" ] && TA="$TV/tomnoaa.vin $TV/tomnoaa16.vdb $TV/tomnoaa.vcf --model $TOM_MODEL"
[ -n "${DONNA_MODEL:-}" ] && DA="$DV/crysmara.vin $DV/crysmara16.vdb $DV/crysmara.vcf --model $DONNA_MODEL"
$P word_pitch.py $SY $O/tom /home/wags/Documents/Speechify/demos/text/cem.txt $TA --words zzz > /dev/null 2>&1
$P word_pitch.py $SY $O/tom /mnt/d/__crs/wayback_by_speaker/tom/mlb_20081103110423_NWS_Warning.txt $TA --words zzz > /dev/null 2>&1
for t in $Y/crawford.txt $Y/avoid.txt $S/archive/donna_r2/IL_KXI41_CDW_WI_2011_000.txt; do
    $P word_pitch.py $SY $O/donna $t $DA --words zzz > /dev/null 2>&1
done
echo "== $NAME $*"
echo "-- Tom, Sioux Falls (real / asked / chosen, each minus its median; then the end of the word, absolute)"
$P real_vs_model.py $O/tom/cem.words.json $S/archive/tom_r2_fa SD_WXM28_CEM_SD_2010_000 $TM --words south,dakota,agency,twenty,boiled 2>&1 | grep -E "follows|^ +[0-9]+ (south|dakota|agency|twenty|boiled)" | head -n 8 | cut -c1-150
echo "-- Donna, Crawford County"
$P real_vs_model.py $O/donna/crawford.words.json $Y crawford_all $DM --floor 100 --ceil 400 --words the,national,service,county,huron,seneca 2>&1 | grep -E "follows|^ +[0-9]+ (the|national|service|county|huron|seneca)" | head -n 10 | cut -c1-150
echo "-- Donna, Wisconsin"
$P real_vs_model.py $O/donna/IL_KXI41_CDW_WI_2011_000.words.json $S/archive/donna_r2_fa IL_KXI41_CDW_WI_2011_000 $DM --floor 100 --ceil 400 --words the,transmitted 2>&1 | grep -E "follows|^ +[0-9]+ (the|transmitted)" | head -n 3 | cut -c1-150
echo "-- lengths (model / real)"
$P rate_cmp.py $O/donna/avoid.wav $Y/avoid.txt $Y/avoid_all.TextGrid --words avoid,windows 2>&1 | grep -E "^ +(avoid|windows)" | cut -c1-110
$P rate_cmp.py $O/donna/crawford.wav $Y/crawford.txt $Y/crawford_all.TextGrid --words thunderstorm 2>&1 | grep -E "^ +thunderstorm" | head -n 1 | cut -c1-110
