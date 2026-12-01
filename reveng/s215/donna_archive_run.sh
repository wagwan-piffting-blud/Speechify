#!/bin/bash
# Every Donna-labelled turn of the CRS Archive through the run labeller, with the corrected timing (forced aligner
# word times + RUN_SHIFT_MS=-36). Her selector crysmara.s215, uncut CrysMara.
#   ./donna_archive_run.sh [SHARDS=4]
#   -> /home/wags/ctmp/s2lab/archive/donna_all{,_fe,_fa,_out}; progress in donna_all.log, per-clip shares in donna_all_out/clips.txt
set -u
SH=${1:-4}
A=/home/wags/ctmp/s2lab/archive
P=/home/wags/.venvs/speechify/bin/python
V=/home/wags/ctmp/s2lab/donna/voice
L=$A/donna_all.log
cd /home/wags/Documents/Speechify/reveng/s215
echo "$(date +%H:%M:%S) start" > $L
$P archive_clips.py cut Donna $A/donna_all >> $L 2>&1
echo "$(date +%H:%M:%S) clips cut" >> $L
$P /home/wags/Documents/Speechify/s2lab/tools/swi_fe_dump.py $A/donna_all_fe --jobs 8 $A/donna_all/*.txt 2>&1 | tail -n 1 | cut -c1-200 >> $L
echo "$(date +%H:%M:%S) front end done: $(ls $A/donna_all_fe | wc -l) files" >> $L
$P fa_align.py grids $A/donna_all $A/donna_all_fe $A/donna_all_fa > $A/donna_all_fa.log 2>&1
tail -n 1 $A/donna_all_fa.log >> $L
echo "$(date +%H:%M:%S) word times done" >> $L
export RUN_SHIFT_MS=-36
./voice_labeller.sh $A/donna_all_fa $A/donna_all_fe $A/donna_all_out $V $V/crysmara.s215 "" "" $SH > /dev/null 2>&1
cat $A/donna_all_out/log.txt >> $L
$P labels_clips.py $A/donna_all_out/labels > $A/donna_all_out/clips.txt 2>&1
tail -n 4 $A/donna_all_out/clips.txt >> $L
echo "$(date +%H:%M:%S) done" >> $L
