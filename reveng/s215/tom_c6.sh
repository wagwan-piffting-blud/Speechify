#!/bin/bash
# Cohesive Tom v6 ("restored_c6") on restore_c2/voice/all:
#   1. Reuses restored_c3's clean archive + prose_c2_conf2 + WXN99 + punctuated pins pool (archive/restored_c3_{fe,dense,tgt})
#      and two-tracker creak-filtered archive pitch (clip_pitch/tom_w2s_cc)
#   2. Retrains --only-props 5 (pitch start/mid/end + voicing + log-duration) at higher capacity (num_leaves=85, min_data=35,
#      1200 F0 trees, 900 voicing/dur trees, all folds) so general + NWS syllable durations and pitch peaks are crisp
#   3. Retrains selector with --m-unlisted 20 --p-unlisted 24, --contour-v3, and --cohesive-v4 (v2_flags = 15):
#      - +4.5 voiced intra-phoneme (h0->h1) splice guard (on both jt-listed and unlisted jumps) + 0.5*wJ edge-net check on jt
#      - <15ms jump sliver guard (prevents WSOLA <1.5-cycle starvation while preserving fast flaps inside unbroken runs)
#      - Non-prose carrier jump penalty (de-prioritizes dip*/letter* robotic prompts when news*/weather* prose fits)
#      - Tight symmetric wF=3.10, wFree=0.15 contour + duration tracking, reduced wT=0.12 (less 48-prop weather noise),
#        and balanced bL=-0.55, wE=1.45, wU=0.42 matching bridged stay_m's 16.6% leave rate
set -euo pipefail
TAG=${1:-restored_c6}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/restore_c2/voice/all
B=$S/s215model/restored_c3
O=$S/s215model/$TAG
P=/home/wags/.venvs/speechify/bin/python

cd /home/wags/Documents/Speechify/reveng/s215
if [ -e "$O" ]; then echo "tag $TAG is already in use"; exit 1; fi
source tom_env.sh
export S215_FE=$S/swife/tom S215_TG=$S/tgt/tom S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/tom S215_SPLIT=1200,1230,1335
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=$S/dense/tom_restored_c21_alts S215_ACOUSTIC=$V/acoustic.npy

mkdir -p "$O/props" "$O/chain" "$O/golden"
step() { echo "$(date +%H:%M:%S) $1" | tee -a "$O/steps.txt"; }
fail() { step "FAILED: $1"; exit 1; }

cp "$B/jc_net.npz" "$O/"
cp "$B"/props/*.txt "$B/props/unit_props.npy" "$B/props/names.json" "$B/props/voiced_f0.flag" "$O/props/"
rm -f "$O/props/sd.npy"

EXTRA="$A/restored_c3_fe,$A/restored_c3_dense,$A/restored_c3_tgt,1.0"
PAR_F0='{"num_leaves": 85, "min_data_in_leaf": 35, "lambda_l2": 2.5, "cat_smooth": 12.0, "cat_l2": 10.0, "learning_rate": 0.08}'
POPTS="--trees 900 --f0-trees 1200 --all-folds --no-rank-eval --voiced-f0 --only-props 5 --fast-only --base $B/props --edge-props $O/jc_net.npz --edge-dims 12 --more-props
       --audio-labels $S/clip_pitch/tom --extra-audio $S/clip_pitch/tom_w2s_cc --max-extra-audio 0 --skip-x-pins --extra $EXTRA --f0-stop 50 --save $O/props"

step "1 pitch + voicing + duration targets (--only-props 5, 1200/900 trees, all folds)"
$P target_probe.py $POPTS --f0-params "$PAR_F0" > "$O/4_props.log" 2>&1 || fail "target_probe"

W='{"bL": -0.55, "cw": 0.38, "f0Gain": 1.32, "jtb": 0.85, "jtc": 4.20, "wE": 1.45, "wF": 3.10, "wFree": 0.15, "wJ": 0.90, "wLow": 2.20, "wLowFree": 0.85, "wLowVoiced": 0.65, "wP": 0.62, "wT": 0.12, "wU": 0.42}'
CHAIN="--train 1200 --dev 30 --test 25 --eval-at 1200 --k 300 --lists --targets $S215_TG --negs all --max-negs 56 --entry lambdarank --join-net $O/jc_net.npz
       --jt --contour-v3 --cohesive-v4 --f0-gain 1.32 --curve --unit --pair --m-unlisted 20 --p-unlisted 24 --target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock --props $O/props
       --extra $EXTRA --extra-skip stay --per-clip 120 --extra-unit-cap 16"

step "2 selector + golden export (--contour-v3 --cohesive-v4 --m-unlisted 20 --p-unlisted 24)"
$P tom_chain.py $CHAIN --save "$O/chain" --golden "$O/golden" --golden-clips 3 --golden-weights "$W" > "$O/5_chain.log" 2>&1 || fail "tom_chain"
rm -f "$O/chain/entry_X.npz"

step "3 pack + C parity verification"
$P s215_pack.py model "$O/golden" "$O/chain" "$O/props" "$O/tomnoaa.s215" > "$O/7_pack.log" 2>&1 || fail "pack model"
$P s215_pack.py gold "$O/golden" >> "$O/7_pack.log" 2>&1 || fail "pack gold"
/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_s215_check "$O/tomnoaa.s215" --fe "$S215_FE" "$O"/golden/*.gold > "$O/8_check.txt" 2>&1 || fail "check"
step "done"
tail -n 6 "$O/8_check.txt"
