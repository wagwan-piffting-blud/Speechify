#!/bin/bash
# Clean CrysMara v8 ("donna_v8"):
#   1. Reuses donna_v7's un-clipped 95..360 Hz female archive pitch (clip_pitch/donna_all_cc360),
#      audio-settled 328k archive pool (donna_a2_w3_pool), and clean 1x pins (pins/donna_v7)
#   2. Retrains --only-props 5 (pitch start/mid/end + voiced + length (log)) on the full 328k settled archive pool
#      so list-comma proper nouns like ", Milwaukee," get crisp 2.1.5 durations instead of donna_v3's 150-190ms drag
#   3. --contour-v3 (v2_flags & 4u):
#      - 0.125/0.75/0.125 peak-preserving F0 smoothing
#      - Per-utterance voiced-mean pivot for f0Gain (expands H* peaks up and unstressed valleys down symmetrically
#        around the sentence's actual voiced baseline rather than .vin's prompt-skewed mean)
#      - Pure symmetric voiced-pitch target distance + duration outlier guard in slot_td, paired with low cw=0.16
#        so cross-recording transitions follow prosodic accents instead of hugging adjacent units flatly
set -euo pipefail
TAG=${1:-donna_v8}
COPIES=${2:-5}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=${DONNA_V:-$S/donna/voice}
B=$S/s215model/donna_v3
O=$S/s215model/$TAG
PINS=$S/pins/donna_v7
CLEAN_EXTRA=$S/clean_extra/donna_root
POOL=$A/donna_a2_w3_pool
CP_EXTRA=$S/clip_pitch/donna_all_cc360
P=/home/wags/.venvs/speechify/bin/python

cd /home/wags/Documents/Speechify/reveng/s215
if [ -e "$O" ] || [ -e "$A/${TAG}_fe" ]; then echo "tag $TAG is already in use"; exit 1; fi
source tom_env.sh
source donna_env.sh
export S215_FE=$S/swife/donna_b S215_TG=$S/tgt/donna_b S215_CP=$S/clip_pitch/donna_b S215_CLIPS=$S/donna/clips_b
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=$S/dense/donna_cm_b2_alts S215_ACOUSTIC=$V/acoustic.npy

mkdir -p "$O/props" "$O/chain" "$O/golden" "$A/${TAG}_fe" "$A/${TAG}_dense" "$A/${TAG}_tgt"
step() { echo "$(date +%H:%M:%S) $1" | tee -a "$O/steps.txt"; }
fail() { step "FAILED: $1"; exit 1; }

step "1 extra set: settled archive ($POOL) + WXN99 + clean pins x $COPIES"
for f in "$POOL"/*.json; do
    b=$(basename "$f" .json)
    [ -f "$A/donna_a2_fe/$b.fe" ] || continue
    [ -f "$A/donna_a2_tgt/$b.npy" ] || continue
    ln -s "$f" "$A/${TAG}_dense/$b.json"
    ln -s "$A/donna_a2_fe/$b.fe" "$A/${TAG}_fe/$b.fe"
    ln -s "$A/donna_a2_tgt/$b.npy" "$A/${TAG}_tgt/$b.npy"
done

for R in "$PINS" "$CLEAN_EXTRA"; do
    n=1
    [ "$R" = "$PINS" ] && n=$COPIES
    for f in "$R"/dense/*.json; do
        b=$(basename "$f" .json)
        [ -f "$R/tgt/$b.npy" ] || continue
        for k in $(seq 1 $n); do
            ln -s "$f" "$A/${TAG}_dense/x_${b}_$k.json"
            ln -s "$R/fe/$b.fe" "$A/${TAG}_fe/x_${b}_$k.fe"
            ln -s "$R/tgt/$b.npy" "$A/${TAG}_tgt/x_${b}_$k.npy"
        done
    done
done
step "   $(ls "$A/${TAG}_dense" | wc -l) extra clips ($(ls "$A/${TAG}_dense" | rg -c '^x_' || true) x_ clips)"

cp "$B/jc_net.npz" "$O/"
cp "$B"/props/*.txt "$B/props/unit_props.npy" "$B/props/names.json" "$B/props/voiced_f0.flag" "$O/props/"
rm -f "$O/props/sd.npy"

EXTRA="$A/${TAG}_fe,$A/${TAG}_dense,$A/${TAG}_tgt,1.0"
PAR_F0='{"num_leaves": 95, "min_data_in_leaf": 30, "lambda_l2": 2.0, "cat_smooth": 10.0, "cat_l2": 10.0, "learning_rate": 0.09}'
POPTS="--trees 900 --f0-trees 1200 --all-folds --no-rank-eval --voiced-f0 --only-props 5 --fast-only --base $B/props --edge-props $O/jc_net.npz --edge-dims 12 --more-props
       --audio-labels $S/clip_pitch/donna_b --extra-audio $CP_EXTRA --max-extra-audio 0 --dedup-x-pins --save $O/props --extra $EXTRA --f0-stop 55"

step "2 pitch + voicing + duration targets (--only-props 5 on settled 328k archive pool, all folds)"
$P target_probe.py $POPTS --f0-params "$PAR_F0" > "$O/4_props.log" 2>&1 || fail "target_probe"

W='{"bL": -0.65, "cw": 0.28, "f0Gain": 1.85, "jtb": 0.68, "jtc": 3.65, "wE": 1.38, "wF": 3.70, "wFree": 0.12, "wJ": 0.72, "wLow": 2.1, "wLowFree": 0.78, "wLowVoiced": 0.7, "wP": 0.58, "wT": 0.16, "wU": 0.36}'
CHAIN="--train 230 --dev 24 --test 50 --eval-at 230 --k 300 --lists --targets $S215_TG --negs all --max-negs 56 --entry lambdarank --join-net $O/jc_net.npz
       --jt --reprice-flat-jt --contour-v3 --f0-gain 1.85 --curve --unit --pair --m-unlisted 20 --p-unlisted 24 --target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock --props $O/props
       --extra $EXTRA --extra-skip stay --per-clip 160 --extra-unit-cap 16"

step "3 selector + golden export (--contour-v3)"
$P tom_chain.py $CHAIN --save "$O/chain" --golden "$O/golden" --golden-clips 3 --golden-weights "$W" > "$O/5_chain.log" 2>&1 || fail "tom_chain"
rm -f "$O/chain/entry_X.npz"

step "4 pack + C parity verification"
$P s215_pack.py model "$O/golden" "$O/chain" "$O/props" "$O/crysmara.s215" > "$O/7_pack.log" 2>&1 || fail "pack model"
$P s215_pack.py gold "$O/golden" >> "$O/7_pack.log" 2>&1 || fail "pack gold"
/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_s215_check "$O/crysmara.s215" --fe "$S215_FE" "$O"/golden/*.gold > "$O/8_check.txt" 2>&1 || fail "check"
step "done"
tail -n 5 "$O/8_check.txt"
