#!/bin/bash
# The whole run labeller for one voice on one folder of clips:
#   selector predictions -> its alternative chains -> forced scores against same-sound takes -> head-to-head ->
#   labels (labels_final.py: confirmed runs + corrections).
#   ./voice_labeller.sh CLIPS_DIR FE_DIR OUT_DIR VOICE_DIR MODEL.s215 [KEY_DENSE_DIR] [STEMS_JSON] [SHARDS=4]
#     VOICE_DIR   holds NAME.vin ... and mtcuf_data/ (retail Tom: /home/wags/Documents/Speechify/en-US/tom with
#                 MTCUF_DATA_OVERRIDE=/home/wags/Documents/mtcuf/data)
#     KEY_DENSE_DIR  "" or a plain-decode folder for clean clips: prints how often a label is right
#     STEMS_JSON     "" or a JSON whose keys are the clips to do
# -> OUT_DIR/{picks.json, alts/, label2/, ab.json, labels/, log.txt}
set -u
C=$1
F=$2
O=$3
V=$4
MODEL=$5
KEY=${6:-}
STEMS=${7:-}
SH=${8:-4}
P=/home/wags/.venvs/speechify/bin/python
mkdir -p $O
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
export S215_VD=$V MTCUF_DATA=${MTCUF_DATA_OVERRIDE:-$V/mtcuf_data} MTCUF_WAYBACK=$C
L=$O/log.txt
echo "$(date +%H:%M:%S) start" > $L
$P guided_cands.py $C $F $O --model $MODEL ${STEMS:+--stems-json $STEMS} >> $L 2>&1
$P selector_alts.py $C $O/picks.json $O/alts --model $MODEL >> $L 2>&1
echo "$(date +%H:%M:%S) proposals done" >> $L
export MTCUF_MODE=frame
for k in $(seq 0 $((SH - 1))); do
    $P run_label2.py $O $F $O/alts $O/label2 --per-pos 3 --shard $k/$SH > $O/label2_$k.log 2>&1 &
done
wait
echo "$(date +%H:%M:%S) forced scores done" >> $L
# SKIP_AB=1: stop here (the gap decoder only needs the forced scores)
if [ -n "${SKIP_AB:-}" ]; then cat $L; exit 0; fi
AB=${AB_SHARDS:-1}
if [ $AB -gt 1 ] && [ ! -f $O/ab.json ]; then
    for k in $(seq 0 $((AB - 1))); do
        $P run_ab.py $O $F $O/label2 $O/ab_part$k.json --shard $k/$AB > $O/ab_part$k.log 2>&1 &
    done
    wait
    $P run_ab.py $O $F $O/label2 $O/ab.json --merge $O/ab_part*.json > $O/ab.log 2>&1
else
    $P run_ab.py $O $F $O/label2 $O/ab.json > $O/ab.log 2>&1
fi
echo "$(date +%H:%M:%S) head-to-head done" >> $L
$P labels_final.py $O/label2 $O/ab.json $O/picks.json $O/labels ${KEY:+--key $KEY} >> $L 2>&1
cat $L
