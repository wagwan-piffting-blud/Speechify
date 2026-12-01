#!/bin/bash
# Reading a voice's archive by vote, step 1 (vote_decode.py) on all its clips.
#   ./vote_run.sh donna|tom [SHARDS=8] [MIN_RECORDINGS=8] [TAG]
#   no TAG: the transcripts as recognised (<voice>_all)        -> /home/wags/ctmp/s2lab/vote/<voice>/{contexts.json,reads/}
#   TAG:    the text of archive_retext_run.sh (<voice>_<TAG>)  -> /home/wags/ctmp/s2lab/vote/<voice>_<TAG>/; words the
#           untagged run already read (same sounds, same stretch of audio) are taken from it
set -u
WHO=$1
SH=${2:-8}
MN=${3:-8}
TAG=${4:-}
S=/home/wags/ctmp/s2lab
A=$S/archive
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
if [ $WHO = donna ]; then V=$S/donna/voice; else V=$S/restore_b/voice/all; fi
F=$A/${WHO}_all_fe
C=$A/${WHO}_all_fa
O=$S/vote/$WHO
RE=
if [ -n "$TAG" ]; then
    RE="--reuse $O,$F,$C"
    F=$A/${WHO}_${TAG}_fe
    C=$A/${WHO}_${TAG}_fa
    O=$S/vote/${WHO}_$TAG
fi
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$C MTCUF_MODE=frame RUN_SHIFT_MS=-36
mkdir -p $O
$P vote_decode.py $F $O --min $MN --shard 0/100000 > $O/contexts.log 2>&1
for k in $(seq 0 $((SH - 1))); do
    ( until $P vote_decode.py $F $O --min $MN --shard $k/$SH $RE >> $O/reads_$k.log 2>&1; do sleep 30; done ) &
done
wait
echo "$(date +%H:%M:%S) $WHO $TAG: $(ls $O/reads | wc -l) clips read"
