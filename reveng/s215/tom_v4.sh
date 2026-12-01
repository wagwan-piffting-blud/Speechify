#!/bin/bash
# Tom with pitch targets that are trained out (installed restored_v3 stopped them at 400 small trees while they were
# still improving: on the clean test clips they follow 2.1.5's pitch with r 0.91 / slope 0.77; trained on, r 0.95 /
# slope 0.89, and they follow the measured pitch of held-back archive clips better too, f0_grid.sh). Everything else
# is restored_v3's recipe as its author ran it: same data, same selector options, same search weights.
#   ./tom_v4.sh [TAG=restored_v4] ['JSON of pitch-model settings'] [TREES=2000] [STOP=60]
#   -> /home/wags/ctmp/s2lab/s215model/TAG/{props,chain,golden,tomnoaa.s215,8_check.txt}; nothing is installed
set -u
TAG=${1:-restored_v4}
PAR=${2:-'{"num_leaves": 127, "min_data_in_leaf": 30, "lambda_l2": 2.0, "cat_smooth": 10.0, "cat_l2": 10.0, "learning_rate": 0.12}'}
TREES=${3:-2000}
STOP=${4:-60}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/restore_b/voice/all
B=$S/s215model/restored_v3
O=$S/s215model/$TAG
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
if [ -e $O ]; then echo "tag $TAG is already in use"; exit 1; fi
source tom_env.sh
export S215_FE=$S/swife/tom S215_TG=$S/tgt/tom S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/tom S215_SPLIT=1200,1230,1335
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=$S/dense/tom_restored_b1_alts S215_ACOUSTIC=$V/acoustic.npy
mkdir -p $O/chain $O/golden
step() { echo "$(date +%H:%M:%S) $1" >> $O/steps.txt; }
fail() { step "FAILED: $1"; echo "FAILED: $1"; exit 1; }
cp $B/jc_net.npz $O/
cp -r $B/props $O/props
rm -f $O/props/sd.npy
EXTRA="$A/tom_w3as_fe,$A/tom_w3as_dense_pool,$A/tom_w3as_tgt,1.0"
OPTS="--trees $TREES --edge-props $O/jc_net.npz --edge-dims 12 --more-props --audio-labels $S/clip_pitch/tom --extra-audio $S/clip_pitch/tom_w2s
      --max-extra-audio 0 --voiced-f0 --extra $EXTRA --only-props 3 --fast-only --base $B/props --f0-stop $STOP --save $O/props"
step "4 pitch targets ($PAR, up to $TREES trees)"
$P target_probe.py $OPTS --f0-params "$PAR" > $O/4_props.log 2>&1 || fail "target_probe"
for f in 0 1; do
    step "4 pitch targets, half $f"
    $P target_probe.py $OPTS --f0-params "$PAR" --fold $f >> $O/4_props.log 2>&1 || fail "target_probe fold $f"
done
W='{"bL": -1.5, "cw": 0.95, "jtb": 1.0, "jtc": 4.5, "wE": 2.5, "wJ": 0.9, "wP": 0.5, "wT": 0.25, "wU": 1.2}'
CHAIN="--train 1200 --dev 30 --test 25 --eval-at 1200 --k 300 --lists --targets $S215_TG --negs all --entry lambdarank --join-net $O/jc_net.npz
       --jt --curve --unit --pair --target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock --props $O/props
       --extra $EXTRA --extra-skip stay --extra-unit-cap 48"
step "5 selector + reference export"
$P tom_chain.py $CHAIN --save $O/chain --golden $O/golden --golden-clips 3 --golden-weights "$W" > $O/5_chain.log 2>&1 || fail "tom_chain"
rm -f $O/chain/entry_X.npz
step "7 pack"
$P s215_pack.py model $O/golden $O/chain $O/props $O/tomnoaa.s215 > $O/7_pack.log 2>&1 || fail "pack model"
$P s215_pack.py gold $O/golden >> $O/7_pack.log 2>&1 || fail "pack gold"
step "8 C selector against the reference"
/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_s215_check $O/tomnoaa.s215 --fe $S215_FE $O/golden/*.gold > $O/8_check.txt 2>&1 || fail "check"
step "done"
grep "follows real pitch" $O/4_props.log | cut -c1-240
grep -E "learned targets for|stay/leave model:|entry model|unit model" $O/5_chain.log | cut -c1-200
cat $O/8_check.txt
