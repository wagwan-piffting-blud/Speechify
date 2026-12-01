#!/bin/bash
# The learned 2.1.5 selector trained from scratch for a built (restored) Tom voice, and packed into the one model file
# spfy's 2.1.5 mode loads. Every step logs into OUT; the script stops at the first step that fails, and a step whose
# result is already there is skipped (delete the result to redo it).
#   ./retrain_voice.sh VOICE_DIR DENSE_DIR TAG
#     VOICE_DIR  tom_restore_build.py output (NAME.vin, NAME8.vdb, uid_map.npy, build.json)
#     DENSE_DIR  the clip labels in that voice's unit numbering (dense_restored.py)
#     TAG        output goes to /home/wags/ctmp/s2lab/s215model/TAG; the model file to VOICE_DIR/<name>.s215
# Steps: 1 decoder data for the voice  2 per-unit acoustic table  3 edge vectors (jc_net.py, as jc_net160)
#        4 learned targets (all clips + the two cross-fitting halves)  5 selector  6 reference export  7 pack
#        8 C selector against the reference
set -u
V=$1
D=$2
TAG=$3
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
P=/home/wags/.venvs/speechify/bin/python
O=/home/wags/ctmp/s2lab/s215model/$TAG
# Another speaker (Donna: donna_env.sh) sets these before calling; the defaults are Tom's.
export S215_FE=${S215_FE:-/home/wags/ctmp/s2lab/swife/tom}
export S215_TG=${S215_TG:-/home/wags/ctmp/s2lab/tgt/tom}
export S215_CLIPS=${S215_CLIPS:-/mnt/d/__crs/wayback_by_speaker/tom}
export S215_SPLIT=${S215_SPLIT:-1200,1230,1335}
CP=${S215_CP:-/home/wags/ctmp/s2lab/clip_pitch/tom}
CHAIN_SPLIT=${S215_CHAIN_SPLIT:---train 1200 --dev 30 --test 105 --eval-at 1200}
CHECK=${S215_CHECK:-/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_s215_check}
NAME=$(basename $V/*.vin .vin)
# S215_MODEL_OUT: write the model somewhere else (a trial that must not replace the voice's current model)
MODEL=${S215_MODEL_OUT:-$V/$NAME.s215}
mkdir -p $O $O/chain $O/golden
step() { echo "$(date +%H:%M:%S) $1" >> $O/steps.txt; }
fail() { step "FAILED: $1"; echo "FAILED: $1"; exit 1; }
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=$D S215_ACOUSTIC=$V/acoustic.npy

if [ ! -f $V/mtcuf_data/units.bin ]; then
    step "1 decoder data"
    MTCUF_DATA=/home/wags/Documents/mtcuf/data $P restore_env.py $V --name $NAME > $O/1_env.log 2>&1 || fail "restore_env"
fi
if [ ! -f $V/acoustic.npy ]; then
    step "2 acoustic table"
    $P /home/wags/Documents/Speechify/s2lab/tools/unit_acoustic.py $V/acoustic.npy > $O/2_acoustic.log 2>&1 || fail "unit_acoustic"
fi
if [ ! -f $O/jc_net.npz ]; then
    if [ -n "${S215_EDGE_NET:-}" ]; then
        # a voice whose join table says nothing takes the network trained on Tom (edge_net_tom.sh)
        step "3 edge vectors, from the network $S215_EDGE_NET"
        $P jc_net.py --apply-net $S215_EDGE_NET --own-norm --save $O/jc_net.npz > $O/3_jc_net.log 2>&1 || fail "jc_net"
    else
        step "3 edge vectors"
        $P jc_net.py --dim 32 --epochs 160 --save $O/jc_net.npz > $O/3_jc_net.log 2>&1 || fail "jc_net"
    fi
fi
if [ -z "$(ls $S215_TG 2>/dev/null | head -1)" ]; then
    step "3b stock targets per clip"
    mkdir -p $S215_TG
    $P slot_targets.py $S215_TG --threads 14 > $O/3b_targets.log 2>&1 || fail "slot_targets"
fi
if [ -z "$(ls $CP 2>/dev/null | head -1)" ]; then
    step "3c pitch from the clips' audio"
    mkdir -p $CP
    $P clip_pitch.py --out $CP > $O/3c_clip_pitch.log 2>&1 || fail "clip_pitch"
fi
# S215_EXTRA "FE_DIR,DENSE_DIR,TARGET_DIR,MIN_CONF": more labelled clips (off-air archive, labels_dense.py) for TRAINING
# only, in the learned targets and in the selector; the dev and held-out clips stay the clean ones of DENSE_DIR
# S215_EXTRA_SKIP "stay,unit": selector parts those clips do not train (tom_chain.py --extra-skip)
EXTRA=${S215_EXTRA:+--extra $S215_EXTRA}
EXTRA_AUD=${S215_EXTRA_CP:+--extra-audio $S215_EXTRA_CP}
OPTS="--trees 400 --edge-props $O/jc_net.npz --edge-dims 12 --more-props --audio-labels $CP $EXTRA_AUD --save $O/props $EXTRA"
if [ ! -f $O/props/prop0.txt ]; then
    step "4 learned targets"
    $P target_probe.py $OPTS > $O/4_props.log 2>&1 || fail "target_probe"
fi
for f in 0 1; do
    if [ ! -f $O/props/fold${f}_prop0.txt ]; then
        step "4 learned targets, half $f"
        $P target_probe.py $OPTS --fold $f >> $O/4_props.log 2>&1 || fail "target_probe fold $f"
    fi
done
CHAIN="$CHAIN_SPLIT --k 300 --lists --targets $S215_TG --negs all --entry lambdarank --join-net $O/jc_net.npz
       --jt --curve --unit --pair --target-term --fast --pair-keep 8 --procs ${S215_PROCS:-22} --weak-joins 0.0 --breaks --no-diag --no-stock --props $O/props $EXTRA ${S215_EXTRA_SKIP:+--extra-skip $S215_EXTRA_SKIP}"
if [ ! -f $O/chain/unit.txt ] || ! grep -q "ALL TERMS ON" $O/5_chain.log 2>/dev/null; then
    step "5 selector"
    $P tom_chain.py $CHAIN --grid top --save $O/chain > $O/5_chain.log 2>&1 || fail "tom_chain"
    rm -f $O/chain/entry_X.npz
fi
W=$($P -c "import re, ast, json; t = open('$O/5_chain.log').read(); print(json.dumps(ast.literal_eval(re.findall(r'\{\'bL\'.*?\}', t)[0])))") || fail "weights"
step "   weights $W"

step "6 reference export"
$P tom_chain.py $CHAIN --load $O/chain --golden $O/golden --golden-clips 3 --golden-weights "$W" > $O/6_golden.log 2>&1 || fail "golden export"

step "7 pack"
$P s215_pack.py model $O/golden $O/chain $O/props $MODEL > $O/7_pack.log 2>&1 || fail "pack model"
$P s215_pack.py gold $O/golden >> $O/7_pack.log 2>&1 || fail "pack gold"

step "8 C selector against the reference"
$CHECK $MODEL --fe $S215_FE $O/golden/*.gold > $O/8_check.txt 2>&1 || fail "check"
step "done"
grep -A3 "ALL TERMS ON" $O/5_chain.log | cut -c1-300
cat $O/8_check.txt
