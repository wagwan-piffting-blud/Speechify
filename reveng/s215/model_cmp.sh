#!/bin/bash
# Models (and experiment settings) of one voice side by side against real 2.1.5: the clean held-out clips (exact
# truth, clean_follow.py), unused archive warnings (warn_score.py), and how far each one's chosen units sit from its
# own targets (target_gap.py). Renders are kept per NAME, so a NAME scored before costs nothing again.
#   ./model_cmp.sh tom|donna REPORT_NAME "NAME=MODEL.s215[;VAR=VALUE...]" ...
#   -> /home/wags/ctmp/s2lab/archive/model_cmp/<voice>_REPORT_NAME.txt
set -u
VOICE=$1
REP=$2
shift 2
S=/home/wags/ctmp/s2lab
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
if [ $VOICE = donna ]; then source donna_env.sh; fi
source tom_env.sh
if [ $VOICE = tom ]; then
    V=$S/restore_b/voice/all; N=tomnoaa; SPLIT=1200,1230,1335; D=$S/dense/tom_restored_b1; FE=$S/swife/tom; TX=/mnt/d/__crs/wayback_by_speaker/tom
else
    # the break-restored texts and their front-end files, as donna_v3 / donna_v5 were trained and scored with
    V=$S/donna/voice; N=crysmara; SPLIT=230,254,304; D=$S/dense/donna_cm_b2; FE=$S/swife/donna_b; TX=$S/donna/clips_b
fi
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data S215_ACOUSTIC=$V/acoustic.npy
R=$S/archive/model_cmp/${VOICE}_$REP.txt
mkdir -p $S/archive/model_cmp
echo "$(date +%H:%M:%S) $VOICE: $*" > $R
echo "clean held-out clips (exact truth):" >> $R
$P clean_follow.py $S/archive/clean_follow/$VOICE 105 $SPLIT $D $FE $TX $V/$N.vin $V/${N}16.vdb $V/$N.vcf "$@" 2>&1 | tail -n $(($# + 1)) >> $R
echo "unused archive warnings (off-air; the CEILING columns are what 2.1.5's own units score):" >> $R
$P warn_score.py $VOICE $S/archive/warn_score/$VOICE 80 "$@" 2>&1 | grep -v -E "UserWarning|warnings.warn" | tail -n +3 >> $R
echo "chosen units against the model's own targets:" >> $R
G=""
for a in "$@"; do
    n=${a%%=*}
    G="$G clean_$n=$S/archive/clean_follow/$VOICE/$n warn_$n=$S/archive/warn_score/$VOICE/$n"
done
$P target_gap.py $G >> $R 2>&1
echo "$(date +%H:%M:%S) done" >> $R
cut -c1-230 $R
