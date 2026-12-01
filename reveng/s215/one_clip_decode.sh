#!/bin/bash
# One off-air archive clip decoded by itself with the frame tracker against a built voice (labels in that voice's
# numbering), then chosen words shown. For prose the archive vote cannot label (no other clip repeats its sentences).
#   ./one_clip_decode.sh STEM VOICE_DIR OUT_ROOT [WORD,WORD...]
#   -> OUT_ROOT/dense/STEM.json, OUT_ROOT/fa (links), OUT_ROOT/fe (link)
set -u
STEM=$1
V=$2
O=$3
WORDS=${4:-}
A=/home/wags/ctmp/s2lab/archive
P=/home/wags/.venvs/speechify/bin/python
mkdir -p $O/fa $O/fe $O/dense
for e in wav TextGrid txt words.json; do
    [ -e $A/tom_r2_fa/$STEM.$e ] && ln -sf $A/tom_r2_fa/$STEM.$e $O/fa/$STEM.$e
done
ln -sf $A/tom_r2_fe/$STEM.fe $O/fe/$STEM.fe
cd /home/wags/Documents/mtcuf
MTCUF_MODE=frame RUN_SHIFT_MS=-36 MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$O/fa $P tools/wb_dense.py $O/dense --fe $O/fe --jobs 1 > $O/dense/_decode.log 2>&1
echo "decode exit $?"
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
$P -c "
import json, collections
d = json.load(open('$O/dense/$STEM.json')); p = d['positions']; l = [q for q in p if q['unit'] >= 0]
c = collections.Counter('4+' if q['conf'] >= 4 else '2-4' if q['conf'] >= 2 else '1-2' if q['conf'] >= 1 else 'under 1' for q in l)
print(len(p), 'half-phones;', len(l), 'labelled; by confidence:', dict(c))"
if [ -n "$WORDS" ]; then
    S215_VD=$V MTCUF_DATA=$V/mtcuf_data S215_ACOUSTIC=$V/acoustic.npy $P dense_show.py $O/dense/$STEM.json $O/fe/$STEM.fe $WORDS 2>&1 | cut -c1-110
fi
