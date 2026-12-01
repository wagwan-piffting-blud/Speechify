#!/bin/bash
# model_cmp.sh for a Tom voice built with a new recording: the same held-out forecasts (exact truth, in that voice's
# numbering) and the same unused archive warnings, for models of that voice.
#   ./c_cmp.sh K REPORT_NAME "NAME=MODEL.s215[;VAR=VALUE...]" ...      (K: restore_K/voice/all, dense/tom_restored_K1)
#   -> /home/wags/ctmp/s2lab/archive/model_cmp/tom_REPORT_NAME.txt
set -u
K=$1
REP=$2
shift 2
S=/home/wags/ctmp/s2lab
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
V=$S/restore_$K/voice/all
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data S215_ACOUSTIC=$V/acoustic.npy WARN_TOM_VOICE=$V
R=$S/archive/model_cmp/tom_$REP.txt
echo "$(date +%H:%M:%S) tom on $V: $*" > $R
echo "clean held-out clips (exact truth):" >> $R
$P clean_follow.py $S/archive/clean_follow/tom_$K 105 1200,1230,1335 $S/dense/tom_restored_${K}1 $S/swife/tom /mnt/d/__crs/wayback_by_speaker/tom \
    $V/tomnoaa.vin $V/tomnoaa16.vdb $V/tomnoaa.vcf "$@" 2>&1 | tail -n $(($# + 1)) >> $R
echo "unused archive warnings (off-air; the CEILING columns are what 2.1.5's own units score):" >> $R
$P warn_score.py tom $S/archive/warn_score/tom_$K 80 "$@" 2>&1 | grep -v -E "UserWarning|warnings.warn" | tail -n +3 >> $R
echo "chosen units against the model's own targets:" >> $R
G=""
for a in "$@"; do
    n=${a%%=*}
    G="$G clean_$n=$S/archive/clean_follow/tom_$K/$n warn_$n=$S/archive/warn_score/tom_$K/$n"
done
$P target_gap.py $G >> $R 2>&1
echo "$(date +%H:%M:%S) done" >> $R
cut -c1-230 $R
