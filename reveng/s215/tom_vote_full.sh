#!/bin/bash
# Full-data Tom (learned targets on 1,200 clean clips, as restored_b1) PLUS archive vote labels under the looser rule
# that truth supports (8 votes, 3x the runner-up, 30% of the reads, word edges included: winner = 2.1.5's unit 93.9%
# on his clean held-out clips), every 4th labelled archive clip. Vote clips train the targets and the landing /
# position parts of the selector, not its stay and per-unit parts (the donna_w3 recipe).
#   ./tom_vote_full.sh [TAG=restored_w3] [DATA=tom_w2]
#   -> archive/DATA_dense (all clips), archive/DATAs_{dense,fe,tgt} (every 4th), s215model/TAG/tomnoaa.s215,
#      report archive/TAG_vote.txt; then the two sentences the user listens to, in archive/TAG_ear/
set -u
TAG=${1:-restored_w3}
DT=${2:-tom_w2}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/restore_b/voice/all
VD=$S/vote/tom_r2
P=/home/wags/.venvs/speechify/bin/python
O=$S/s215model/$TAG
R=$A/${TAG}_vote.txt
cd /home/wags/Documents/Speechify/reveng/s215
if [ -e $O ] || [ -e $A/${DT}_dense ]; then echo "tag $TAG or data $DT is already in use"; exit 1; fi
source tom_env.sh
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data RUN_SHIFT_MS=-36
echo "$(date +%H:%M:%S) $TAG = full-data Tom + vote labels ($DT: 8 votes / 3x / 30% / edges), every 4th clip, not in stay + per-unit parts" > $R
$P vote_tally.py $VD $A/tom_r2_fe $VD/labels_$DT --minv 8 --ratio 3 --share 0.3 --edges 2>&1 | tail -n 1 | cut -c1-300 >> $R
MTCUF_WAYBACK=$A/tom_r2_fa $P labels_dense.py $VD/labels_$DT $A/tom_r2_fe $A/${DT}_dense --min-share 0.005 >> $R 2>&1
mkdir -p $A/${DT}s_dense $A/${DT}s_fe $A/${DT}s_tgt
k=0
for f in $A/${DT}_dense/*.json; do
    if [ $((k % 4)) -eq 0 ]; then
        b=$(basename $f .json)
        ln -s $f $A/${DT}s_dense/$b.json
        ln -s $A/tom_r2_fe/$b.fe $A/${DT}s_fe/$b.fe
        for t in $A/tom_w1s_tgt $A/tom_w1_tgt; do
            if [ -f $t/$b.npy ] && [ ! -f $A/${DT}s_tgt/$b.npy ]; then cp $t/$b.npy $A/${DT}s_tgt/$b.npy; fi
        done
    fi
    k=$((k + 1))
done
echo "$(date +%H:%M:%S) ${DT}s: $(ls $A/${DT}s_dense | wc -l) clips ($(ls $A/${DT}s_tgt | wc -l) with targets already)" >> $R
S215_ACOUSTIC=$V/acoustic.npy $P slot_targets.py $A/${DT}s_tgt --fe $A/${DT}s_fe --texts $A/tom_r2_fa --threads 12 > $A/${DT}s_tgt.log 2>&1
# one target training at a time: wait for the small-data Tom runs
while pgrep -f "tom_vote_subset.sh" > /dev/null; do sleep 30; done
echo "$(date +%H:%M:%S) training" >> $R
export S215_FE=$S/swife/tom S215_TG=$S/tgt/tom S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/tom S215_SPLIT=1200,1230,1335
export S215_MODEL_OUT=$O/tomnoaa.s215 S215_EXTRA=$A/${DT}s_fe,$A/${DT}s_dense,$A/${DT}s_tgt,1.0 S215_EXTRA_SKIP=stay,unit
mkdir -p $O
cp $S/s215model/restored_b1/jc_net.npz $O/
./retrain_voice.sh $V $S/dense/tom_restored_b1 $TAG > $A/${TAG}_train.log 2>&1 || { echo "$(date +%H:%M:%S) FAILED training" >> $R; cat $R; exit 1; }
./voice_eval.sh $V $S/dense/tom_restored_b1 $TAG > $A/${TAG}_eval.log 2>&1
echo "$(date +%H:%M:%S) clean held-out clips (restored_b1: 84.4% whole words, 88.5% units):" >> $R
grep -A2 "ALL TERMS ON" $O/5_chain.log | tail -n 1 | cut -c1-140 >> $R
tail -n 1 $O/8_check.txt >> $R
[ -f $S/s215model/restored_b2/9_picks.json ] && $P picks_paired.py $S/s215model/restored_b2/9_picks.json $O/9_picks.json $S/swife/tom >> $R 2>&1
unset S215_EXTRA S215_EXTRA_SKIP
SY=/home/wags/ctmp/spfy_build_s215spr/src/cli/spfy_synth
E=$A/${TAG}_ear
mkdir -p $E
T1="Move to a basement or an interior room on the lowest floor of a sturdy building."
T2="The National Weather Service in Des Moines has issued a tornado warning for, Monroe County in south central Iowa, until 6:15 PM CDT."
for m in restored_b1:$V/tomnoaa.s215 $TAG:$O/tomnoaa.s215; do
    n=${m%%:*}
    f=${m#*:}
    $P word_swap.py $SY $V $f "$T1" lowest $E/lowest_$n.wav >> $R 2>&1
    $P word_swap.py $SY $V $f "$T2" for $E/warning_for_$n.wav >> $R 2>&1
done
echo "$(date +%H:%M:%S) done" >> $R
cat $R
