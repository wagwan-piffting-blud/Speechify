#!/bin/bash
# A Tom voice with one new recording, end to end: built from restore_b/voice/all (tom_piece_build.py, 16 kHz through
# the expander), proved, the per-unit tables carried over, every label set moved to its numbering (the recording's
# units written in where clean clips and pins speak its words; archive labels a clean clip contradicts dropped),
# then the learned targets AND the selector trained on those labels. Nothing is installed.
#   ./restore_piece_run.sh K PIECE
#     K      short tag: the voice goes to restore_K/voice/all, labels get the suffix _K1, the model is restored_K1
#     PIECE  restore/pieces/PIECE.{json,npy}
#   -> restore_K/summary.txt, s215model/restored_K1/tomnoaa.s215
set -u
K=$1
PIECE=$2
S=/home/wags/ctmp/s2lab
V=$S/restore_$K/voice/all
SRC=$S/restore_b/voice/all
B=/home/wags/ctmp/spfy_build_linux32/src/cli
T=/home/wags/Documents/Speechify/en-US/tom
P=/home/wags/.venvs/speechify/bin/python
R=$S/restore_$K/summary.txt
L=$S/restore_$K
BASE=$S/s215model/restored_${K}_base
FE=$S/swife/tom
cd /home/wags/Documents/Speechify/reveng/s215
if [ -e $L ] || [ -e $BASE ] || [ -e $S/s215model/restored_${K}1 ]; then echo "tag $K is already in use"; exit 1; fi
source tom_env.sh
mkdir -p $L/voice
say() { echo "$(date +%H:%M:%S) $1" >> $R; }
date > $R
say "0 voice build"
S215_FE=$FE MTCUF_DATA=/home/wags/Documents/mtcuf/data $P tom_piece_build.py $SRC $V $PIECE > $L/build.log 2>&1 || { say "FAILED: build"; exit 1; }
MTCUF_DATA=/home/wags/Documents/mtcuf/data $P tom_piece16.py $V $PIECE --wav $L/${PIECE}_16k.wav > $L/build16.log 2>&1 || { say "FAILED: 16 kHz"; exit 1; }
grep -E "^$PIECE|wrote|16 kHz entry" $L/build.log $L/build16.log | cut -c1-260 >> $R
say "1 proofs"
$B/spfy_vb_verify --vin $V/tomnoaa.vin --vdb $V/tomnoaa8.vdb --ref-vin $T/tom.vin > $L/verify.log 2>&1
if diff <(grep -E "WARN|FAIL" $S/restore_b/voice/verify_all.log) <(grep -E "WARN|FAIL" $L/verify.log) > /dev/null; then w="warnings same as restore_b's"; else w="WARNINGS DIFFER FROM restore_b's"; fi
say "   verify: $(tail -1 $L/verify.log); $w"
MTCUF_DATA=/home/wags/Documents/mtcuf/data $P restore_gate2.py $V --n 600 > $L/gate2.log 2>&1
say "   stock output: $(grep 'sentences identical' $L/gate2.log)"
say "2 decoder data, acoustic table"
MTCUF_DATA=/home/wags/Documents/mtcuf/data $P restore_env.py $V --name tomnoaa > $L/env.log 2>&1 || { say "FAILED: restore_env"; exit 1; }
MTCUF_DATA=$V/mtcuf_data $P /home/wags/Documents/Speechify/s2lab/tools/unit_acoustic.py $V/acoustic.npy > $L/acoustic.log 2>&1 || { say "FAILED: unit_acoustic"; exit 1; }
say "3 per-unit tables"
S215_VD=$V MTCUF_DATA=$V/mtcuf_data S215_ACOUSTIC=$V/acoustic.npy $P voice_tables_extend.py $SRC $S/s215model/restored_v4/jc_net.npz $S/s215model/restored_v4/props \
    $BASE/jc_net.npz $BASE/props > $L/tables.log 2>&1 || { say "FAILED: voice_tables_extend"; exit 1; }
grep -E "explained|unit_props:|acoustic table" $L/tables.log | cut -c1-260 >> $R
S215_VD=$V $P -c "
from prsl_audit import own_keys
from rank_fit import Voice
from tom_choice import VD
import json
vo = Voice(VD); _, half = own_keys(vo)
pc = json.load(open(VD / 'build.json'))['pieces'][-1]
print('   halves of the new units as the selector reads them:', [int(half[u]) for u in pc['new_uids']])" >> $R 2>&1
say "4 label sets"
D=$S/dense/tom_restored_${K}1
$P dense_remap.py $V $S/dense/tom_restored_b1_alts $FE ${D}_alts --fill > $L/labels.log 2>&1 || { say "FAILED: labels"; exit 1; }
$P dense_remap.py $V $S/dense/tom_restored_b1 $FE $D --fill >> $L/labels.log 2>&1
mkdir -p $S/pins/tom_$K $S/clean_extra/tom_root_$K
for d in fe txt; do
    [ -e $S/pins/tom_$K/$d ] || ln -s $S/pins/tom/$d $S/pins/tom_$K/$d
    [ -e $S/clean_extra/tom_root_$K/$d ] || ln -s $S/clean_extra/tom_root/$d $S/clean_extra/tom_root_$K/$d
done
$P dense_remap.py $V $S/pins/tom/dense $S/pins/tom/fe $S/pins/tom_$K/dense --fill --ref-fe $FE >> $L/labels.log 2>&1
$P dense_remap.py $V $S/pins/tom/test_dense $S/pins/tom/fe $S/pins/tom_$K/test_dense --fill --ref-fe $FE >> $L/labels.log 2>&1
$P dense_remap.py $V $S/clean_extra/tom_root/dense $S/clean_extra/tom_root/fe $S/clean_extra/tom_root_$K/dense >> $L/labels.log 2>&1
$P dense_remap.py $V $S/archive/tom_w3as_dense_pool $S/archive/tom_w3as_fe $S/archive/tom_w3as_dense_pool_${K}1 --fill --ref-fe $FE >> $L/labels.log 2>&1
S215_VD=$V MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$S/archive/tom_r2_fa MTCUF_MODE=frame RUN_SHIFT_MS=-36 \
    $P dense_settle_conflicts.py $D $FE $S/archive/tom_w3as_dense_pool_${K}1 $S/archive/tom_w3as_fe $S/archive/tom_w3as_dense_pool_${K}1cc --train 1200 \
    >> $L/labels.log 2>&1 || { say "FAILED: settle conflicts"; exit 1; }
grep -E "given the new recording|contradicted and dropped" $L/labels.log | cut -c1-230 >> $R
say "5 targets and selector"
TOM_TRAIN_PROPS=1 TOM_V=$V TOM_B=$BASE TOM_DENSE=${D}_alts TOM_PINS=$S/pins/tom_$K ./tom_v7.sh restored_${K}1 10 $S/archive/tom_w3as_dense_pool_${K}1cc $S/clean_extra/tom_root_$K \
    > $L/train.log 2>&1
tail -n 8 $L/train.log | cut -c1-230 >> $R
say "done"
