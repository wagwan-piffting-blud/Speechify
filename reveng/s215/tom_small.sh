#!/bin/bash
# "Small-data Tom": the restored Tom voice trained as if only 300 clean clips existed (learned targets AND selector on
# clips [0, 300) of the shuffled list; restored_b1 has the targets on 1,200), scored on the usual 105 clean held-out
# clips. This is Donna's situation with a real answer key, so archive labels can be judged against 2.1.5 itself:
#   ./tom_small.sh TAG                         clean clips only
#   ./tom_small.sh TAG DATA_TAG [SKIP]         plus archive/DATA_TAG_{fe,dense,tgt} as extra training clips
#                                              (SKIP e.g. "stay,unit": selector parts they do not train)
#   -> s215model/TAG (model s215model/TAG/tomnoaa.s215), one line in archive/tom_small.txt
#   reference points: restored_b1 (targets on 1,200 clean clips) 88.5% units / 84.4% whole words
set -u
TAG=$1
DT=${2:-}
SKIP=${3:-}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/restore_b/voice/all
O=$S/s215model/$TAG
R=$A/tom_small.txt
cd /home/wags/Documents/Speechify/reveng/s215
if [ -e $O ]; then echo "tag $TAG is already in use"; exit 1; fi
source tom_env.sh
export S215_FE=$S/swife/tom S215_TG=$S/tgt/tom S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/tom S215_SPLIT=300,1230,1335
export S215_MODEL_OUT=$O/tomnoaa.s215
[ -n "$DT" ] && export S215_EXTRA=$A/${DT}_fe,$A/${DT}_dense,$A/${DT}_tgt,1.0
[ -n "$SKIP" ] && export S215_EXTRA_SKIP=$SKIP
mkdir -p $O
cp $S/s215model/restored_b1/jc_net.npz $O/
./retrain_voice.sh $V $S/dense/tom_restored_b1 $TAG > $A/${TAG}_train.log 2>&1 || { echo "$(date +%H:%M:%S) $TAG FAILED" >> $R; exit 1; }
./voice_eval.sh $V $S/dense/tom_restored_b1 $TAG > $A/${TAG}_eval.log 2>&1
echo "$(date +%H:%M:%S) $TAG = Tom, targets + selector on 300 clean clips${DT:+, plus $DT}${SKIP:+ (not in: $SKIP)}" >> $R
grep -A2 "ALL TERMS ON" $O/5_chain.log | tail -n 1 | cut -c1-140 >> $R
tail -n 1 $O/8_check.txt >> $R
cat $R
