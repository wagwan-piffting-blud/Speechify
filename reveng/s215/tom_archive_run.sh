#!/bin/bash
# Every Tom-labelled turn of the CRS Archive through the run labeller, against the RESTORED Tom voice (restore_b: the
# unit numbering Tom's selector is trained in), with forced-aligner word times + RUN_SHIFT_MS=-36.
#   ./tom_archive_run.sh prep            cut the clips, front end, word times   (light; ~30 min)
#   ./tom_archive_run.sh smoke           the labeller on 6 pilot clips with the restored voice (a few minutes)
#   ./tom_archive_run.sh label [SHARDS=10]   the labeller on everything (about 17 h)
#   -> /home/wags/ctmp/s2lab/archive/tom_all{,_fe,_fa,_out}; progress in tom_all.log
set -u
MODE=$1
SH=${2:-10}
A=/home/wags/ctmp/s2lab/archive
P=/home/wags/.venvs/speechify/bin/python
V=/home/wags/ctmp/s2lab/restore_b/voice/all
L=$A/tom_all.log
cd /home/wags/Documents/Speechify/reveng/s215
export RUN_SHIFT_MS=-36
case $MODE in
prep)
    echo "$(date +%H:%M:%S) start" > $L
    $P archive_clips.py cut Tom $A/tom_all >> $L 2>&1
    echo "$(date +%H:%M:%S) clips cut" >> $L
    ls $A/tom_all/*.txt > $A/tom_all_texts.lst
    xargs -a $A/tom_all_texts.lst -n 500 $P /home/wags/Documents/Speechify/s2lab/tools/swi_fe_dump.py $A/tom_all_fe --jobs 8 > $A/tom_all_fe.log 2>&1
    echo "$(date +%H:%M:%S) front end done: $(ls $A/tom_all_fe | wc -l) files" >> $L
    $P fa_align.py grids $A/tom_all $A/tom_all_fe $A/tom_all_fa > $A/tom_all_fa.log 2>&1
    tail -n 1 $A/tom_all_fa.log >> $L
    echo "$(date +%H:%M:%S) word times done" >> $L
    ;;
smoke)
    rm -rf $A/tom_smoke
    ./voice_labeller.sh $A/tom_pilot_fa $A/tom_pilot_fe $A/tom_smoke $V $V/tomnoaa.s215 "" $A/tom_smoke_stems.json 4 > /dev/null 2>&1
    cat $A/tom_smoke/log.txt
    $P labels_clips.py $A/tom_smoke/labels | tail -n 12
    ;;
label)
    echo "$(date +%H:%M:%S) labeller start" >> $L
    AB_SHARDS=6 ./voice_labeller.sh $A/tom_all_fa $A/tom_all_fe $A/tom_all_out $V $V/tomnoaa.s215 "" "" $SH > /dev/null 2>&1
    cat $A/tom_all_out/log.txt >> $L
    $P labels_clips.py $A/tom_all_out/labels > $A/tom_all_out/clips.txt 2>&1
    tail -n 4 $A/tom_all_out/clips.txt >> $L
    echo "$(date +%H:%M:%S) done" >> $L
    ;;
esac
