#!/bin/bash
# Tom's archive vote (vote_run.sh tom 8 8 r2) as extra training clips: tally -> labels -> clip-label files -> stock
# targets, then the two small-data Tom models that use them (tom_small.sh), scored on his CLEAN held-out clips.
#   ./tom_vote_data.sh [DATA_TAG=tom_w1] [MINV=5] [RATIO=2] [SHARE=0.5]
#   -> archive/DATA_TAG_{dense,fe,tgt}; s215model/tom_s1 (vote clips everywhere), tom_s3 (not in stay + per-unit parts);
#      report archive/tom_small.txt (tom_s0 = clean only must be there first)
set -u
DT=${1:-tom_w1}
MV=${2:-5}
RT=${3:-2}
SHR=${4:-0.5}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=$S/restore_b/voice/all
VD=$S/vote/tom_r2
P=/home/wags/.venvs/speechify/bin/python
R=$A/tom_small.txt
cd /home/wags/Documents/Speechify/reveng/s215
if [ -e $A/${DT}_dense ]; then echo "data tag $DT is already in use"; exit 1; fi
source tom_env.sh
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data RUN_SHIFT_MS=-36
echo "$(date +%H:%M:%S) $DT: Tom's vote, $MV votes / ${RT}x / share $SHR, inner half-phones" >> $R
$P vote_tally.py $VD $A/tom_r2_fe $VD/labels_$DT --gap $A/tom_all_out/gap --picks $A/tom_all_out/picks.json --old-fe $A/tom_all_fe \
    --minv $MV --ratio $RT --share $SHR 2>&1 | cut -c1-420 >> $R
MTCUF_WAYBACK=$A/tom_r2_fa $P labels_dense.py $VD/labels_$DT $A/tom_r2_fe $A/${DT}_dense --min-share 0.005 >> $R 2>&1
mkdir -p $A/${DT}_fe
for f in $A/${DT}_dense/*.json; do b=$(basename $f .json); ln -sf $A/tom_r2_fe/$b.fe $A/${DT}_fe/$b.fe; done
S215_ACOUSTIC=$V/acoustic.npy $P slot_targets.py $A/${DT}_tgt --fe $A/${DT}_fe --texts $A/tom_r2_fa --threads 16 > $A/${DT}_tgt.log 2>&1
echo "$(date +%H:%M:%S) $(tail -n 1 $A/${DT}_tgt.log | cut -c1-200)" >> $R
./tom_small.sh tom_s1 $DT > /dev/null 2>&1
./tom_small.sh tom_s3 $DT stay,unit > /dev/null 2>&1
echo "$(date +%H:%M:%S) done" >> $R
cat $R
