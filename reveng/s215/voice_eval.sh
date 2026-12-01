#!/bin/bash
# A trained voice's selector (retrain_voice.sh) scored again on its held-out clips, this time next to stock 3.0.5
# selection without pins on the same clips; per-slot picks of 2.1.5 / the selector / stock are kept for listening.
#   [source donna_env.sh;] ./voice_eval.sh VOICE_DIR DENSE_DIR TAG
# -> /home/wags/ctmp/s2lab/s215model/TAG/9_eval.log, 9_picks.json, stock_cache/
set -u
V=$1
D=$2
TAG=$3
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
P=/home/wags/.venvs/speechify/bin/python
O=/home/wags/ctmp/s2lab/s215model/$TAG
export S215_FE=${S215_FE:-/home/wags/ctmp/s2lab/swife/tom}
export S215_TG=${S215_TG:-/home/wags/ctmp/s2lab/tgt/tom}
export S215_CLIPS=${S215_CLIPS:-/mnt/d/__crs/wayback_by_speaker/tom}
export S215_SPLIT=${S215_SPLIT:-1200,1230,1335}
CHAIN_SPLIT=${S215_CHAIN_SPLIT:---train 1200 --dev 30 --test 105 --eval-at 1200}
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=$D S215_ACOUSTIC=$V/acoustic.npy
JNET=""
[ -f $O/jc_net.npz ] && JNET="--join-net $O/jc_net.npz"
$P tom_chain.py $CHAIN_SPLIT --k 300 --lists --targets $S215_TG --negs all --entry lambdarank $JNET \
    --jt --curve --unit --pair --target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --props $O/props \
    ${S215_EXTRA:+--extra $S215_EXTRA} --grid top --load $O/chain --reuse-prep --stock-cache $O/stock_cache --dump-picks $O/9_picks.json > $O/9_eval.log 2>&1
rm -f $O/chain/prep.pkl $O/chain/entry_X.npz
grep -E "exact unit|ALL TERMS ON" -A0 $O/9_eval.log | cut -c1-260
grep -A3 "ALL TERMS ON" $O/9_eval.log | cut -c1-300
