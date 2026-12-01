#!/bin/bash
# Donna again, on clip texts with the lost phrase breaks put back (clip_breaks.py -> donna/clips_b): front-end output,
# decode, training and the held-out score next to stock, all under new names so donna_v1 stays as it is.
#   ./donna_breaks_run.sh [JOBS=6]
# -> swife/donna_b, dense/donna_cm_b1, tgt/donna_b, clip_pitch/donna_b, s215model/donna_b1 (model: donna_b1/crysmara.s215)
set -u
JOBS=${1:-6}
S=/home/wags/ctmp/s2lab
C=$S/donna/clips_b
V=$S/donna/voice
L=$S/donna/breaks_run.log
P=/home/wags/.venvs/speechify/bin/python
say() { echo "$(date +%H:%M:%S) $1" >> $L; }
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
source donna_env.sh

say "front-end output for the repaired texts"
$P /home/wags/Documents/Speechify/s2lab/tools/swi_fe_dump.py $S/swife/donna_b --jobs 12 $C/*.txt > $S/donna/b1_fe.log 2>&1 || { say "FAILED fe dump"; exit 1; }
say "$(tail -n 1 $S/donna/b1_fe.log | cut -c1-200)"

say "decode"
mkdir -p $S/dense/donna_cm_b1
( cd /home/wags/Documents/mtcuf && MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$C $P tools/wb_dense.py $S/dense/donna_cm_b1 --fe $S/swife/donna_b --jobs $JOBS > $S/donna/b2_dense.log 2>&1 ) || { say "FAILED decode"; exit 1; }
say "$(ls $S/dense/donna_cm_b1/*.json | wc -l) json files in the decode folder"

export S215_FE=$S/swife/donna_b S215_TG=$S/tgt/donna_b S215_CP=$S/clip_pitch/donna_b S215_CLIPS=$C
export S215_MODEL_OUT=$S/s215model/donna_b1/crysmara.s215
say "training"
./retrain_voice.sh $V $S/dense/donna_cm_b1 donna_b1 > $S/donna/b3_train.log 2>&1 || { say "FAILED training"; exit 1; }
say "held-out score next to stock"
./voice_eval.sh $V $S/dense/donna_cm_b1 donna_b1 > $S/donna/b4_eval.log 2>&1 || { say "FAILED eval"; exit 1; }
say "done"
grep "exact unit" $S/s215model/donna_b1/9_eval.log | cut -c1-200
