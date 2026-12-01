#!/bin/bash
# More true labels from the CLEAN audio Donna already has: her 230 clean training clips through the run labeller and
# the gap decoder (shortlist and confirm), added to the plain decode's labels wherever it was unsure, then her
# selector retrained on that. Dev and held-out clips keep their labels, so the score compares with donna_b1 (79.7%).
#   ./donna_densify.sh [MARGIN=2.0] [SHARDS=6]
#   -> dense/donna_cm_b2, s215model/donna_b2 (model: s215model/donna_b2/crysmara.s215), summary archive/densify.txt
set -u
MG=${1:-2.0}
SH=${2:-6}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/donna/voice
P=/home/wags/.venvs/speechify/bin/python
R=$A/densify.txt
O=$A/dz_donna
MODEL=$S/s215model/donna_b1/crysmara.s215
C=$S/donna/clips_b
F=$S/swife/donna_b
D=$S/dense/donna_cm_b1
D2=$S/dense/donna_cm_b2
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
source donna_env.sh
export S215_FE=$F S215_TG=$S/tgt/donna_b S215_CP=$S/clip_pitch/donna_b S215_CLIPS=$C
export S215_DENSE=$D S215_VD=$V MTCUF_DATA=$V/mtcuf_data S215_ACOUSTIC=$V/acoustic.npy
echo "$(date +%H:%M:%S) start (margin $MG)" > $R
mkdir -p $O
if [ ! -d $O/labels ]; then
    $P clean_stems.py 0 230 $A/dz_donna_stems.json >> $R 2>&1
    ./voice_labeller.sh $C $F $O $V $MODEL $D $A/dz_donna_stems.json $SH > /dev/null 2>&1
    tail -n 5 $O/log.txt | cut -c1-200 >> $R
fi
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$C MTCUF_MODE=frame
if [ ! -f $O/gap.done ]; then
    for k in $(seq 0 $((SH - 1))); do
        $P gap_decode.py $O $F $O/label2 $O/gap --model $MODEL --shard $k/$SH > $O/gap_$k.log 2>&1 &
    done
    wait
    touch $O/gap.done
fi
echo "$(date +%H:%M:%S) gaps decoded" >> $R
unset MTCUF_MODE
$P gap_check.py $O/gap $D 2>&1 | cut -c1-330 >> $R
$P labels_gap.py $O/gap $O/labels_m$MG --margin $MG --key $D >> $R 2>&1
$P dense_merge.py $D $O/labels_m$MG $D2 >> $R 2>&1
$P dense_stats.py $D2 >> $R 2>&1
export S215_MODEL_OUT=$S/s215model/donna_b2/crysmara.s215
./retrain_voice.sh $V $D2 donna_b2 > $A/donna_b2_train.log 2>&1
./voice_eval.sh $V $D2 donna_b2 > $A/donna_b2_eval.log 2>&1
echo "$(date +%H:%M:%S) donna_b2 trained (clean clips with the labeller's extra labels)" >> $R
grep -A2 "ALL TERMS ON" $S/s215model/donna_b2/5_chain.log | tail -n 1 | cut -c1-140 >> $R
$P picks_paired.py $S/s215model/donna_b1/9_picks.json $S/s215model/donna_b2/9_picks.json $F >> $R 2>&1
export S215_DENSE=$D
$P picks_ctx.py donna_b1 donna_s6 donna_b2 2>&1 | tail -n 5 >> $R
echo "$(date +%H:%M:%S) done" >> $R
cat $R
