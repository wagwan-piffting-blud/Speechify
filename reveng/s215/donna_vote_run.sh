#!/bin/bash
# Donna's selector retrained on her clean clips (donna_b2's labels) PLUS the archive labels read by vote, and scored
# twice against donna_b2: on the 50 held-out clean clips, and on the vote's own test set (held-out recordings).
#   ./donna_vote_run.sh TAG [MINV=5] [RATIO=2] [SHARE=0.5]     (inner half-phones only; see vote_tally.py)
#   needs: vote/donna_r2 (vote_run.sh donna 8 8 r2) and vote/donna_r2/picks_b2 (guided_cands.py on test_stems.json)
#   -> s215model/TAG/crysmara.s215, report /home/wags/ctmp/s2lab/archive/TAG_vote.txt
set -u
TAG=$1
MV=${2:-5}
RT=${3:-2}
SHR=${4:-0.5}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/donna/voice
VD=$S/vote/donna_r2
P=/home/wags/.venvs/speechify/bin/python
R=$A/${TAG}_vote.txt
cd /home/wags/Documents/Speechify/reveng/s215
# retrain_voice.sh takes up an existing model folder where it stopped: a tag in use would silently reuse that model
if [ -e $S/s215model/$TAG ] || [ -e $A/${TAG}_dense ]; then echo "tag $TAG is already in use"; exit 1; fi
source tom_env.sh
source donna_env.sh
echo "$(date +%H:%M:%S) start" > $R
S215_VD=$V $P vote_tally.py $VD $A/donna_r2_fe $VD/labels_$TAG --gap $A/donna_all_out/gap --picks $A/donna_all_out/picks.json --old-fe $A/donna_all_fe \
    --minv $MV --ratio $RT --share $SHR --split 2>&1 | cut -c1-420 >> $R
LD_OPTS="--min-share 0.005" CLEAN_DENSE=$S/dense/donna_cm_b2 ./donna_archive_retrain.sh $TAG $VD/labels_$TAG $A/donna_r2_fa $A/donna_r2_fe > /dev/null 2>&1
tail -n 6 $A/$TAG.log | cut -c1-300 >> $R
export S215_FE=$S/swife/donna_b S215_TG=$S/tgt/donna_b S215_CP=$S/clip_pitch/donna_b S215_CLIPS=$S/donna/clips_b
export S215_EXTRA=$A/${TAG}_fe,$A/${TAG}_dense,$A/${TAG}_tgt,1.0
./voice_eval.sh $V $S/dense/donna_cm_b2 $TAG > $A/${TAG}_eval.log 2>&1
echo "$(date +%H:%M:%S) clean held-out clips, donna_b2 against $TAG:" >> $R
$P picks_paired.py $S/s215model/donna_b2/9_picks.json $S/s215model/$TAG/9_picks.json $S/swife/donna_b >> $R 2>&1
unset S215_EXTRA
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$A/donna_r2_fa
$P guided_cands.py $A/donna_r2_fa $A/donna_r2_fe $VD/picks_$TAG --model $S/s215model/$TAG/crysmara.s215 --stems-json $VD/test_stems.json > $VD/picks_$TAG.log 2>&1
echo "$(date +%H:%M:%S) the vote's test recordings:" >> $R
$P vote_score.py $VD/test_key.json donna_b2=$VD/picks_b2/picks.json $TAG=$VD/picks_$TAG/picks.json >> $R 2>&1
$P vote_score.py $VD/test_key.json donna_b2=$VD/picks_b2/picks.json $TAG=$VD/picks_$TAG/picks.json --minv 12 >> $R 2>&1
echo "$(date +%H:%M:%S) done" >> $R
cat $R
