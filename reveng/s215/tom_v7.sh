#!/bin/bash
# tom_v5.sh with the archive label folder as a parameter: Tom's selector trained on the 1,200 clean clips, the archive
# clips labelled by POOL_DENSE (e.g. the vote labels with the ones a clean recording contradicts taken out,
# dense_drop_conflicts.py), the pins as ADDITIONAL clips, and further clip folders; restored_v4's pitch targets.
#   ./tom_v6.sh TAG COPIES POOL_DENSE [MORE_ROOT ...]
#     COPIES      how many times each pin entry is put in
#     POOL_DENSE  archive label folder (its clips' fe / tgt are archive/tom_w3as_fe, archive/tom_w3as_tgt)
#     MORE_ROOT   folders holding fe/ dense/ txt/ of further clips, each taken once
#   -> s215model/TAG/tomnoaa.s215 (nothing installed), archive/TAG_{fe,dense,tgt} (the combined extra set)
set -u
TAG=$1
COPIES=$2
POOL=$3
shift 3
S=/home/wags/ctmp/s2lab
A=$S/archive
# tom_v7.sh = tom_v6.sh for another built voice: TOM_V (voice folder), TOM_B (folder holding that voice's jc_net.npz and
# props/), TOM_DENSE (the clean clips' labels in its numbering), TOM_PINS (pin clips in its numbering) replace the defaults
V=${TOM_V:-$S/restore_b/voice/all}
B=${TOM_B:-$S/s215model/restored_v4}
O=$S/s215model/$TAG
PINS=${TOM_PINS:-$S/pins/tom}
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
if [ -e $O ] || [ -e $A/${TAG}_fe ]; then echo "tag $TAG is already in use"; exit 1; fi
[ -d $POOL ] || { echo "no folder $POOL"; exit 1; }
source tom_env.sh
export S215_FE=$S/swife/tom S215_TG=$S/tgt/tom S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/tom S215_SPLIT=1200,1230,1335
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=${TOM_DENSE:-$S/dense/tom_restored_b1_alts} S215_ACOUSTIC=$V/acoustic.npy
mkdir -p $O/chain $O/golden $A/${TAG}_fe $A/${TAG}_dense $A/${TAG}_tgt
step() { echo "$(date +%H:%M:%S) $1" >> $O/steps.txt; }
fail() { step "FAILED: $1"; echo "FAILED: $1"; exit 1; }
step "extra set: archive clips ($POOL) + pins x $COPIES + $# more folder(s)"
for f in $POOL/*.json; do
    b=$(basename $f .json)
    [ -f $A/tom_w3as_fe/$b.fe ] || continue
    ln -s $f $A/${TAG}_dense/$b.json
    ln -s $A/tom_w3as_fe/$b.fe $A/${TAG}_fe/$b.fe
    [ -f $A/tom_w3as_tgt/$b.npy ] && ln -s $A/tom_w3as_tgt/$b.npy $A/${TAG}_tgt/$b.npy
done
for R in $PINS "$@"; do
    mkdir -p $R/tgt
    $P slot_targets.py $R/tgt --fe $R/fe --texts $R/txt --threads 8 > $R/tgt.log 2>&1
    n=1
    [ $R = $PINS ] && n=$COPIES
    for f in $R/dense/*.json; do
        b=$(basename $f .json)
        [ -f $R/tgt/$b.npy ] || continue
        for k in $(seq 1 $n); do
            ln -s $f $A/${TAG}_dense/x_${b}_$k.json
            ln -s $R/fe/$b.fe $A/${TAG}_fe/x_${b}_$k.fe
            ln -s $R/tgt/$b.npy $A/${TAG}_tgt/x_${b}_$k.npy
        done
    done
done
step "   $(ls $A/${TAG}_dense | wc -l) extra clips ($(ls $A/${TAG}_dense | grep -c '^x_') added ones)"
cp $B/jc_net.npz $O/
cp -r $B/props $O/props
rm -f $O/props/sd.npy
EXTRA="$A/${TAG}_fe,$A/${TAG}_dense,$A/${TAG}_tgt,1.0"
# TOM_TRAIN_PROPS=1: the learned targets are trained here too, on this run's labels (the copied ones were trained on
# archive labels that clean recordings contradict): all 48 at 400 trees as restored_v3's were, then the three pitch
# targets trained out as restored_v4's were
if [ -n "${TOM_TRAIN_PROPS:-}" ]; then
    rm -rf $O/props
    PA="--edge-props $O/jc_net.npz --edge-dims 12 --more-props --audio-labels $S/clip_pitch/tom --extra-audio $S/clip_pitch/tom_w2s --max-extra-audio 0 --voiced-f0 --extra $EXTRA"
    step "4a all targets, 400 trees"
    $P target_probe.py --trees 400 $PA --save $O/props_a > $O/4a_props.log 2>&1 || fail "target_probe (all)"
    for f in 0 1; do
        $P target_probe.py --trees 400 $PA --save $O/props_a --fold $f >> $O/4a_props.log 2>&1 || fail "target_probe (all) fold $f"
    done
    cp -r $O/props_a $O/props
    rm -f $O/props/sd.npy
    PAR='{"num_leaves": 127, "min_data_in_leaf": 30, "lambda_l2": 2.0, "cat_smooth": 10.0, "cat_l2": 10.0, "learning_rate": 0.12}'
    PB="--trees 2000 $PA --only-props 3 --fast-only --base $O/props_a --f0-stop 60 --save $O/props"
    step "4b pitch targets trained out"
    $P target_probe.py $PB --f0-params "$PAR" > $O/4b_props.log 2>&1 || fail "target_probe (pitch)"
    for f in 0 1; do
        $P target_probe.py $PB --f0-params "$PAR" --fold $f >> $O/4b_props.log 2>&1 || fail "target_probe (pitch) fold $f"
    done
fi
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
cat $O/steps.txt
grep -E "extra training clips|learned targets for|stay/leave model:|entry model|unit model" $O/5_chain.log | cut -c1-200
tail -n 3 $O/8_check.txt
