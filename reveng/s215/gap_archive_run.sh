#!/bin/bash
# The gap decoder over the whole Donna archive run (anchors = the confirmed runs in archive/donna_all_out/label2),
# and a wrong-audio control on a sample of clips (each decoded against a clip half the list away).
#   ./gap_archive_run.sh [WORKERS=6] [CONTROL_CLIPS=150]
#   -> archive/donna_all_out/gap, archive/donna_all_out/gap_swap; summary in archive/gap_archive.txt
set -u
N=${1:-6}
NC=${2:-150}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/donna/voice
O=$A/donna_all_out
P=/home/wags/.venvs/speechify/bin/python
R=$A/gap_archive.txt
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$A/donna_all_fa MTCUF_MODE=frame RUN_SHIFT_MS=-36
echo "$(date +%H:%M:%S) start" > $R
for k in 0 1; do
    $P gap_decode.py $O $A/donna_all_fe $O/label2 $O/gap_swap --model $V/crysmara.s215 --swap --clips $NC --shard $k/2 > $O/gap_swap_$k.log 2>&1 &
done
for k in $(seq 0 $((N - 1))); do
    ( until $P gap_decode.py $O $A/donna_all_fe $O/label2 $O/gap --model $V/crysmara.s215 --shard $k/$N >> $O/gap_$k.log 2>&1; do sleep 60; done ) &
done
wait
echo "$(date +%H:%M:%S) decoded: $(ls $O/gap | wc -l) clips" >> $R
$P gap_check.py $O/gap --swap $O/gap_swap 2>&1 | cut -c1-300 >> $R
echo "$(date +%H:%M:%S) done" >> $R
cat $R
