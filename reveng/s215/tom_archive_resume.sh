#!/bin/bash
# Tom's archive run again from the forced scores (its 10 workers died at 347 of 13,081 clips: the frame tracker runs
# on the GPU and ten of them did not fit in 16 GB). Clips already scored are kept; a worker that dies is started
# again; the head-to-heads and labels are redone over everything at the end.
#   ./tom_archive_resume.sh [WORKERS=5]
set -u
N=${1:-5}
A=/home/wags/ctmp/s2lab/archive
P=/home/wags/.venvs/speechify/bin/python
V=/home/wags/ctmp/s2lab/restore_b/voice/all
O=$A/tom_all_out
F=$A/tom_all_fe
L=$A/tom_all.log
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$A/tom_all_fa MTCUF_MODE=frame RUN_SHIFT_MS=-36
echo "$(date +%H:%M:%S) forced scores resumed with $N workers, $(ls $O/label2 | wc -l) clips already scored" >> $L
for k in $(seq 0 $((N - 1))); do
    ( until nice -n 19 $P run_label2.py $O $F $O/alts $O/label2 --per-pos 3 --shard $k/$N >> $O/label2_r$k.log 2>&1; do sleep 60; done ) &
done
wait
echo "$(date +%H:%M:%S) forced scores done: $(ls $O/label2 | wc -l) clips" >> $L
rm -f $O/ab.json $O/ab_part*.json
rm -rf $O/labels
for k in 0 1 2 3; do
    nice -n 19 $P run_ab.py $O $F $O/label2 $O/ab_part$k.json --shard $k/4 > $O/ab_part$k.log 2>&1 &
done
wait
$P run_ab.py $O $F $O/label2 $O/ab.json --merge $O/ab_part*.json > $O/ab.log 2>&1
echo "$(date +%H:%M:%S) head-to-head done" >> $L
$P labels_final.py $O/label2 $O/ab.json $O/picks.json $O/labels >> $L 2>&1
$P labels_clips.py $O/labels > $O/clips.txt 2>&1
tail -n 4 $O/clips.txt >> $L
echo "$(date +%H:%M:%S) done" >> $L
