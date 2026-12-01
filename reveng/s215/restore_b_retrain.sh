#!/bin/bash
# The selector trained for the restored Tom voice of restore_b (27 gaps: + weather2_005 from RealSpeak), once the
# machine is free: waits for Donna's run (donna_breaks_run.sh) to end, then clip labels in the new numbering, then
# retrain_voice.sh. Model -> restore_b/voice/all/tomnoaa.s215; logs s215model/restored_b1.
#   ./restore_b_retrain.sh
set -u
V=/home/wags/ctmp/s2lab/restore_b/voice/all
D=/home/wags/ctmp/s2lab/dense/tom_restored_b1
L=/home/wags/ctmp/s2lab/donna/breaks_run.log
until grep -qE "done|FAILED" $L; do sleep 30; done
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
/home/wags/.venvs/speechify/bin/python dense_restored.py $V $D > /home/wags/ctmp/s2lab/restore_b/dense.log 2>&1 || { tail -3 /home/wags/ctmp/s2lab/restore_b/dense.log; exit 1; }
tail -n 2 /home/wags/ctmp/s2lab/restore_b/dense.log
./retrain_voice.sh $V $D restored_b1
