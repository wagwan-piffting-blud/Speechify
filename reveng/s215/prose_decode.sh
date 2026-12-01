#!/bin/bash
# Off-air archive clips of PROSE products decoded one by one with the frame tracker against a built voice. The archive
# vote only labels wording that repeats across clips (warning boilerplate); one-off prose gets nothing from it, and
# prose is where the selector errs. A single clip gives confident labels for a small share of its half-phones.
# Left out: clips the warning score renders (they stay unused) and the clips named in SKIP (texts the user judges).
#   ./prose_decode.sh VOICE_DIR OUT_ROOT JOBS TYPE [TYPE ...]      e.g. CEM HWO SVS LAE EVI ADR FLS CDW
#   -> OUT_ROOT/{fa,fe} (links), OUT_ROOT/dense/<stem>.json, OUT_ROOT/summary.txt
set -u
V=$1
O=$2
JOBS=$3
shift 3
A=/home/wags/ctmp/s2lab/archive
P=/home/wags/.venvs/speechify/bin/python
SKIP="SD_WXM28_CEM_SD_2010_000"
mkdir -p $O/fa $O/fe $O/dense
n=0
for t in "$@"; do
    for g in $A/tom_r2_fa/*_${t}_*.TextGrid $A/tom_r2_fa/*_${t}s_*.TextGrid; do
        [ -e $g ] || continue
        s=$(basename $g .TextGrid)
        case " $SKIP " in *" $s "*) continue ;; esac
        [ -e $A/warn_score/tom/v5_pins/$s.words.json ] && continue
        [ -e $A/tom_r2_fe/$s.fe ] || continue
        for e in wav TextGrid txt words.json; do
            [ -e $A/tom_r2_fa/$s.$e ] && ln -sf $A/tom_r2_fa/$s.$e $O/fa/$s.$e
        done
        ln -sf $A/tom_r2_fe/$s.fe $O/fe/$s.fe
        n=$((n + 1))
    done
done
echo "$(date +%H:%M:%S) $n clips of types $* -> $O" > $O/summary.txt
cd /home/wags/Documents/mtcuf
MTCUF_MODE=frame RUN_SHIFT_MS=-36 MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$O/fa $P tools/wb_dense.py $O/dense --fe $O/fe --jobs $JOBS > $O/dense/_decode.log 2>&1
echo "$(date +%H:%M:%S) decode exit $?" >> $O/summary.txt
$P -c "
import json, glob, collections
c = collections.Counter(); nf = 0
for f in glob.glob('$O/dense/*.json'):
    nf += 1
    for q in json.load(open(f))['positions']:
        c['half-phones'] += 1
        if q['unit'] >= 0:
            c['4+' if q['conf'] >= 4 else '2-4' if q['conf'] >= 2 else '1-2' if q['conf'] >= 1 else 'under 1'] += 1
print(nf, 'clips decoded;', dict(c))" >> $O/summary.txt
cat $O/summary.txt
