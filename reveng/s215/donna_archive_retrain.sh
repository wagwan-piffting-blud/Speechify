#!/bin/bash
# Donna's selector retrained on her clean Wayback clips (break-restored texts, as donna_b1) PLUS off-air archive labels
# from the run labeller. The archive clips only train; the dev and the 50 held-out clips are the same clean ones as
# donna_b1 (79.7% units / 56.1% words), so the score at the end compares directly.
#   ./donna_archive_retrain.sh TAG LABELS_DIR ARCHIVE_CLIPS_DIR ARCHIVE_FE_DIR
#     LABELS_DIR         labels_final.py output
#     ARCHIVE_CLIPS_DIR  the aligner's folder (TextGrid + wav + txt), e.g. archive/donna_pilot_fa
#   DATA_TAG=OTHER  reuse archive/OTHER_{dense,fe,tgt} (already made) instead of converting LABELS_DIR again
#   SEED_TAG=OTHER  start from s215model/OTHER's edge vectors and all-clip target models (same data, same options)
#   MIN_CONF=4.5    confirmed labels only (5 = confirmed, 4 = corrected)
#   LD_OPTS="..."   extra options for labels_dense.py (vote labels are sparse: --min-share 0.005)
#   CLEAN_DENSE=DIR the clean clips' label folder (default dense/donna_cm_b1; dense/donna_cm_b2 = with the labeller's extra labels)
# -> archive/TAG_dense, archive/TAG_tgt, s215model/TAG (model: s215model/TAG/crysmara.s215; her voice folder is not touched)
set -u
TAG=$1
LAB=$2
C=$3
F=$4
DT=${DATA_TAG:-$TAG}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/donna/voice
P=/home/wags/.venvs/speechify/bin/python
L=$A/$TAG.log
say() { echo "$(date +%H:%M:%S) $1" >> $L; }
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
source donna_env.sh
export RUN_SHIFT_MS=-36
echo "$(date +%H:%M:%S) start" > $L
if [ ! -d $A/${DT}_tgt ]; then
    MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$C $P labels_dense.py $LAB $F $A/${DT}_dense ${LD_OPTS:-} >> $L 2>&1 || { say "FAILED labels_dense"; exit 1; }
    mkdir -p $A/${DT}_fe
    for f in $A/${DT}_dense/*.json; do b=$(basename $f .json); ln -sf $F/$b.fe $A/${DT}_fe/$b.fe; done
    say "stock targets for the archive clips"
    MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_ACOUSTIC=$V/acoustic.npy $P slot_targets.py $A/${DT}_tgt --fe $A/${DT}_fe --texts $C --threads 8 > $A/${DT}_tgt.log 2>&1 || { say "FAILED slot_targets"; exit 1; }
    say "$(tail -n 1 $A/${DT}_tgt.log | cut -c1-200)"
fi
if [ -n "${SEED_TAG:-}" ] && [ ! -d $S/s215model/$TAG/props ]; then
    mkdir -p $S/s215model/$TAG/props
    cp $S/s215model/$SEED_TAG/jc_net.npz $S/s215model/$TAG/
    cp $S/s215model/$SEED_TAG/props/prop[0-9]*.txt $S/s215model/$SEED_TAG/props/unit_props.npy $S/s215model/$SEED_TAG/props/names.json $S/s215model/$TAG/props/
    say "seeded from $SEED_TAG"
fi
export S215_FE=$S/swife/donna_b S215_TG=$S/tgt/donna_b S215_CP=$S/clip_pitch/donna_b S215_CLIPS=$S/donna/clips_b
export S215_MODEL_OUT=$S/s215model/$TAG/crysmara.s215
export S215_EXTRA=$A/${DT}_fe,$A/${DT}_dense,$A/${DT}_tgt,${MIN_CONF:-1.0}
say "training"
./retrain_voice.sh $V ${CLEAN_DENSE:-$S/dense/donna_cm_b1} $TAG > $A/${TAG}_train.log 2>&1 || { say "FAILED training"; exit 1; }
say "done"
grep -E "extra" $S/s215model/$TAG/4_props.log $S/s215model/$TAG/5_chain.log | cut -c1-240 >> $L
grep -A3 "ALL TERMS ON" $S/s215model/$TAG/5_chain.log | cut -c1-300 >> $L
cat $L
