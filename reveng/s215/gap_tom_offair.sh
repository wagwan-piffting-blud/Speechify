#!/bin/bash
# The gap decoder on off-air TOM (restored voice): 150 of the 1,376 archive clips already scored, right audio and
# wrong audio. Tom's off-air audio carries 1.5-2x the evidence per unit of Donna's, where the gap decoder got <1%.
#   ./gap_tom_offair.sh [CLIPS=150]   -> /home/wags/ctmp/s2lab/archive/gap_tom_offair.txt
set -u
NC=${1:-150}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/restore_b/voice/all
O=$A/tom_all_out
P=/home/wags/.venvs/speechify/bin/python
R=$A/gap_tom_offair.txt
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$A/tom_all_fa MTCUF_MODE=frame RUN_SHIFT_MS=-36
echo "$(date +%H:%M:%S) start" > $R
for k in 0 1; do
    $P gap_decode.py $O $A/tom_all_fe $O/label2 $O/gap --model $V/tomnoaa.s215 --clips $NC --shard $k/2 > $O/gap_$k.log 2>&1 &
    $P gap_decode.py $O $A/tom_all_fe $O/label2 $O/gap_swap --model $V/tomnoaa.s215 --clips $NC --swap --shard $k/2 > $O/gap_swap_$k.log 2>&1 &
done
wait
$P gap_check.py $O/gap --swap $O/gap_swap 2>&1 | cut -c1-300 >> $R
$P gap_split.py $O/gap $O/gap_swap 2>&1 | cut -c1-200 >> $R
echo "$(date +%H:%M:%S) done" >> $R
cat $R
