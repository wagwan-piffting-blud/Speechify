#!/bin/bash
# A packed v2/v3 model scored on its voice's clean held-out clips WITH THE WEIGHTS IT SHIPS (golden/bundle.npz), next to
# the same parts with weights tuned on the dev clips; then the same with another per-unit model put in. Works on a
# copy of the chain folder: the model folder is not written to.
#   [source donna_env.sh;] ./v3_heldout.sh VOICE_DIR DENSE_DIR TAG OUT_DIR [NAME=UNIT_MODEL.txt ...]
#     -> OUT_DIR/ship_fixed.log, ship_tuned.log, ship_picks.json (+ NAME_fixed.log, NAME_tuned.log, NAME_picks.json),
#        report OUT_DIR/report.txt
set -u
V=$1
D=$2
TAG=$3
OUT=$4
shift 4
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
P=/home/wags/.venvs/speechify/bin/python
O=/home/wags/ctmp/s2lab/s215model/$TAG
export S215_FE=${S215_FE:-/home/wags/ctmp/s2lab/swife/tom}
export S215_TG=${S215_TG:-/home/wags/ctmp/s2lab/tgt/tom}
export S215_CLIPS=${S215_CLIPS:-/mnt/d/__crs/wayback_by_speaker/tom}
export S215_SPLIT=${S215_SPLIT:-1200,1230,1335}
CHAIN_SPLIT=${S215_CHAIN_SPLIT:---train 1200 --dev 30 --test 105 --eval-at 1200}
STOCK=${S215_STOCK_CACHE:-/home/wags/ctmp/s2lab/s215model/restored_w3/stock_cache}
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=$D S215_ACOUSTIC=$V/acoustic.npy
mkdir -p $OUT
R=$OUT/report.txt
W=$($P -c "import numpy as np; print(str(np.load('$O/golden/bundle.npz', allow_pickle=True)['weights']))")
echo "$(date +%H:%M:%S) $TAG on its held-out clips; shipped weights $W" > $R
ARGS="$CHAIN_SPLIT --k 300 --lists --targets $S215_TG --negs all --entry lambdarank --join-net $O/jc_net.npz
      --jt --curve --unit --pair --target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --props $O/props --grid top"
run() {
    name=$1
    unit=$2
    C=$OUT/chain_$name
    mkdir -p $C
    cp $O/chain/stay.txt $O/chain/entry.txt $O/chain/pair.txt $C/
    cp $unit $C/unit.txt
    $P tom_chain.py $ARGS --load $C --save-prep --stock-cache $STOCK --dump-picks $OUT/${name}_picks.json --grid-fixed "$W" > $OUT/${name}_fixed.log 2>&1
    echo "$(date +%H:%M:%S) $name, shipped weights:" >> $R
    grep -A2 "ALL TERMS ON" $OUT/${name}_fixed.log | tail -n 1 | cut -c1-330 >> $R
    $P tom_chain.py $ARGS --load $C --reuse-prep --no-stock > $OUT/${name}_tuned.log 2>&1
    echo "$(date +%H:%M:%S) $name, weights tuned on dev:" >> $R
    grep -A2 "ALL TERMS ON" $OUT/${name}_tuned.log | tail -n 1 | cut -c1-330 >> $R
    rm -f $C/prep.pkl $C/entry_X.npz
}
run ship $O/chain/unit.txt
for a in "$@"; do
    run ${a%%=*} ${a#*=}
done
echo "$(date +%H:%M:%S) done" >> $R
cat $R
