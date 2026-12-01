#!/bin/bash
# Tom's vote labels cover 12,352 archive clips (595,650 labelled half-phones), twice what his 300 clean clips hold;
# the selector's training rows grow with it (300 candidates per labelled half-phone). This takes every STEP-th clip
# of archive/tom_w1_dense as data tag tom_w1s (targets already built for a clip are reused), then trains the two
# small-data Tom models with them (tom_small.sh), scored on his clean held-out clips.
#   ./tom_vote_subset.sh [STEP=4]     -> archive/tom_w1s_{dense,fe,tgt}, s215model/tom_s1, tom_s3, report archive/tom_small.txt
set -u
STEP=${1:-4}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/restore_b/voice/all
P=/home/wags/.venvs/speechify/bin/python
R=$A/tom_small.txt
cd /home/wags/Documents/Speechify/reveng/s215
if [ -e $A/tom_w1s_dense ]; then echo "data tag tom_w1s is already in use"; exit 1; fi
source tom_env.sh
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data RUN_SHIFT_MS=-36
mkdir -p $A/tom_w1s_dense $A/tom_w1s_fe $A/tom_w1s_tgt
k=0
for f in $A/tom_w1_dense/*.json; do
    if [ $((k % STEP)) -eq 0 ]; then
        b=$(basename $f .json)
        ln -s $f $A/tom_w1s_dense/$b.json
        ln -s $A/tom_r2_fe/$b.fe $A/tom_w1s_fe/$b.fe
        [ -f $A/tom_w1_tgt/$b.npy ] && cp $A/tom_w1_tgt/$b.npy $A/tom_w1s_tgt/$b.npy
    fi
    k=$((k + 1))
done
echo "$(date +%H:%M:%S) tom_w1s: every ${STEP}th clip of tom_w1 = $(ls $A/tom_w1s_dense | wc -l) clips ($(ls $A/tom_w1s_tgt | wc -l) with targets already)" >> $R
S215_ACOUSTIC=$V/acoustic.npy $P slot_targets.py $A/tom_w1s_tgt --fe $A/tom_w1s_fe --texts $A/tom_r2_fa --threads 16 > $A/tom_w1s_tgt.log 2>&1
echo "$(date +%H:%M:%S) $(tail -n 1 $A/tom_w1s_tgt.log | cut -c1-200)" >> $R
./tom_small.sh tom_s1 tom_w1s > /dev/null 2>&1
./tom_small.sh tom_s3 tom_w1s stay,unit > /dev/null 2>&1
echo "$(date +%H:%M:%S) done" >> $R
cat $R
