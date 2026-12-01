#!/bin/bash
# The pooled archive vote (vote_alts_pass.py arch_pool: one decode over many recordings of the same word in the same
# context, restricted to runs that exist in the voice) for words the count vote could not read, chosen by a pattern
# on the context key "prev|word|next|sounds". Works in a folder of its own; the vote folders are only read.
#   ./pool_words.sh tom|donna NAME 'REGEX' [MIN_PHONES=3] [THREADS=6]
#   -> /home/wags/ctmp/s2lab/vote/<voice>_pool_NAME/pooled_winners.json, log.txt
set -u
VOICE=$1
NAME=$2
PAT=$3
MINP=${4:-3}
TH=${5:-6}
S=/home/wags/ctmp/s2lab
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
if [ $VOICE = donna ]; then
    source donna_env.sh
    source tom_env.sh
    V=$S/donna/voice
else
    source tom_env.sh
    V=$S/restore_b/voice/all
fi
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data S215_ACOUSTIC=$V/acoustic.npy
SRC=$S/vote/${VOICE}_r2
O=$S/vote/${VOICE}_pool_$NAME
mkdir -p $O/reads
$P pool_contexts.py $SRC/contexts.json "$PAT" $O/chosen_cids.json > $O/log.txt 2>&1
$P vote_alts_pass.py arch_pool $SRC $O $S/archive/${VOICE}_r2_fe $S/archive/${VOICE}_r2_fa --pattern "$PAT" --only-pattern \
    --min-phones $MINP --threads $TH >> $O/log.txt 2>&1
grep -E "contexts|arch_pool|^  \+|Traceback|Error" $O/log.txt | cut -c1-260
