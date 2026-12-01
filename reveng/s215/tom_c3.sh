#!/bin/bash
# Clean Tom v3+ ("restored_c3") on restore_c2/voice/all (with zz_noaa_new_radar_in2):
#   1. prsl-anchored half-phone pairing (fixes 76 inverted geminates)
#   2. Two-tracker creak-filtered archive pitch (clip_pitch/tom_w2s_cc) + cropped-tail guard + clean-val early stopping
#   3. Prosody-aware, audio-settled archive conflict labels (tom_w3as_dense_pool_c3, keeping "lowest floor of" whole + --fill radar)
#   4. 95 decoded off-air prose clips at conf >= 2.0 (prose_c2_conf2) + WXN99 clean_extra + punctuated pins (selector only, no fold/val leak)
#   5. WSOLA single-splice seam bridge + bridged-leave supervision in stay_m / entry_m / pair_m
set -euo pipefail
TAG=${1:-restored_c3}
COPIES=${2:-4}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/restore_c2/voice/all
BASE=$S/s215model/restored_c2_base
O=$S/s215model/$TAG
PINS=$S/pins/tom_c2
CLEAN_EXTRA=$S/clean_extra/tom_root_c2
PROSE_RAW=$A/prose_c2
PROSE_C2=$A/prose_c2_conf2
POOL=$A/tom_w3as_dense_pool_c3
P=/home/wags/.venvs/speechify/bin/python

cd /home/wags/Documents/Speechify/reveng/s215
if [ -e "$O" ] || [ -e "$A/${TAG}_fe" ]; then echo "tag $TAG is already in use"; exit 1; fi
source tom_env.sh
export S215_FE=$S/swife/tom S215_TG=$S/tgt/tom S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/tom S215_SPLIT=1200,1230,1335
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=$S/dense/tom_restored_c21_alts S215_ACOUSTIC=$V/acoustic.npy

mkdir -p "$O/chain" "$O/golden" "$A/${TAG}_fe" "$A/${TAG}_dense" "$A/${TAG}_tgt"
step() { echo "$(date +%H:%M:%S) $1" | tee -a "$O/steps.txt"; }
fail() { step "FAILED: $1"; exit 1; }

# Prepare prose_c2_conf2 (conf >= 2.0 only, with txt/fe/dense/tgt)
mkdir -p "$PROSE_C2/dense" "$PROSE_C2/fe" "$PROSE_C2/txt" "$PROSE_C2/tgt"
$P -c "
import json
from pathlib import Path
src = Path('$PROSE_RAW')
dst = Path('$PROSE_C2')
kept_clips = kept_hp = 0
for f in sorted((src / 'dense').glob('*.json')):
    stem = f.stem
    fe_p, txt_p = src / 'fe' / f'{stem}.fe', src / 'fa' / f'{stem}.txt'
    if not (fe_p.exists() and txt_p.exists()):
        continue
    d = json.loads(f.read_text())
    nh = 0
    for q in d['positions']:
        if q['conf'] >= 2.0 and q['unit'] >= 0:
            nh += 1
        else:
            q['unit'], q['conf'] = -1, 0.0
    if nh == 0:
        continue
    (dst / 'dense' / f.name).write_text(json.dumps(d))
    for sub, sp in (('fe', fe_p), ('txt', txt_p)):
        dp = dst / sub / sp.name
        if not dp.exists():
            dp.symlink_to(sp.resolve())
    kept_clips += 1; kept_hp += nh
print(f'prose_c2_conf2: {kept_clips} clips, {kept_hp} confident (conf>=2) half-phones')
" >> "$O/steps.txt"
$P slot_targets.py "$PROSE_C2/tgt" --fe "$PROSE_C2/fe" --texts "$PROSE_C2/txt" --threads 8 > "$PROSE_C2/tgt.log" 2>&1

step "1 extra set: archive ($POOL) + prose_c2_conf2 + WXN99 + punctuated pins x $COPIES"
for f in "$POOL"/*.json; do
    b=$(basename "$f" .json)
    [ -f "$A/tom_w3as_fe/$b.fe" ] || continue
    ln -s "$f" "$A/${TAG}_dense/$b.json"
    ln -s "$A/tom_w3as_fe/$b.fe" "$A/${TAG}_fe/$b.fe"
    [ -f "$A/tom_w3as_tgt/$b.npy" ] && ln -s "$A/tom_w3as_tgt/$b.npy" "$A/${TAG}_tgt/$b.npy"
done

for R in "$PINS" "$CLEAN_EXTRA" "$PROSE_C2"; do
    mkdir -p "$R/tgt"
    [ -s "$R/tgt.log" ] || $P slot_targets.py "$R/tgt" --fe "$R/fe" --texts "$R/txt" --threads 8 > "$R/tgt.log" 2>&1
    n=1
    [ "$R" = "$PINS" ] && n=$COPIES
    for f in "$R"/dense/*.json; do
        b=$(basename "$f" .json)
        [ -f "$R/tgt/$b.npy" ] || continue
        if [ "$R" = "$PINS" ]; then
            # Skip bare mid-sentence rulebook fragments lacking terminal punctuation or containing '<place>'
            ok_pin=$($P -c "t=open('$R/txt/$b.txt').read().strip(); print(int(bool(t) and t[-1] in '.!?' and '<' not in t))")
            [ "$ok_pin" = "1" ] || continue
        fi
        for k in $(seq 1 $n); do
            ln -s "$f" "$A/${TAG}_dense/x_${b}_$k.json"
            ln -s "$R/fe/$b.fe" "$A/${TAG}_fe/x_${b}_$k.fe"
            ln -s "$R/tgt/$b.npy" "$A/${TAG}_tgt/x_${b}_$k.npy"
        done
    done
done
step "   $(ls "$A/${TAG}_dense" | wc -l) extra clips ($(ls "$A/${TAG}_dense" | rg -c '^x_' || true) x_ clips)"

cp "$BASE/jc_net.npz" "$O/"
EXTRA="$A/${TAG}_fe,$A/${TAG}_dense,$A/${TAG}_tgt,1.0"
PA="--edge-props $O/jc_net.npz --edge-dims 12 --more-props --audio-labels $S/clip_pitch/tom --extra-audio $S/clip_pitch/tom_w2s_cc --max-extra-audio 0 --voiced-f0 --skip-x-pins --extra $EXTRA"
PAR_F0='{"num_leaves": 47, "min_data_in_leaf": 60, "lambda_l2": 4.0, "cat_smooth": 20.0, "cat_l2": 12.0, "learning_rate": 0.07}'

step "2 learned targets (48 props + regularized creak-free F0, main + fold0 + fold1 in one pass)"
$P target_probe.py --trees 400 --f0-trees 900 --all-folds --no-rank-eval $PA --f0-params "$PAR_F0" --f0-stop 45 --save "$O/props" > "$O/4_props.log" 2>&1 || fail "target_probe"

# Note: with bridged leaves recovered, stay_m's true leave rate rises from ~9.5% to ~18%, so bL moves from -1.5 to -0.8
W='{"bL": -1.4, "cw": 0.95, "jtb": 1.0, "jtc": 4.2, "wE": 2.5, "wJ": 0.9, "wLow": 1.6, "wLowFree": 1.8, "wLowVoiced": 0.7, "wP": 0.5, "wT": 0.35, "wU": 1.35}'
CHAIN="--train 1200 --dev 30 --test 25 --eval-at 1200 --k 300 --lists --targets $S215_TG --negs all --max-negs 56 --entry lambdarank --join-net $O/jc_net.npz
       --jt --curve --unit --pair --target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock --props $O/props
       --extra $EXTRA --extra-skip stay --per-clip 160 --extra-unit-cap 32"

step "3 selector + golden export"
$P tom_chain.py $CHAIN --save "$O/chain" --golden "$O/golden" --golden-clips 3 --golden-weights "$W" > "$O/5_chain.log" 2>&1 || fail "tom_chain"
rm -f "$O/chain/entry_X.npz"

step "4 pack + C parity verification"
$P s215_pack.py model "$O/golden" "$O/chain" "$O/props" "$O/tomnoaa.s215" > "$O/7_pack.log" 2>&1 || fail "pack model"
$P s215_pack.py gold "$O/golden" >> "$O/7_pack.log" 2>&1 || fail "pack gold"
/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_s215_check "$O/tomnoaa.s215" --fe "$S215_FE" "$O"/golden/*.gold > "$O/8_check.txt" 2>&1 || fail "check"
step "done"
tail -n 5 "$O/8_check.txt"
