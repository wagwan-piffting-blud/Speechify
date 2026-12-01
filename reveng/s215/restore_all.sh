#!/bin/bash
# Every build of the restored Tom voice and its proofs, one after another. Output under restore/voice/<name>;
# one line per proof in restore/voice/summary.txt.
#   ./restore_all.sh
set -u
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
export MTCUF_DATA=/home/wags/Documents/mtcuf/data
P=/home/wags/.venvs/speechify/bin/python
V=/home/wags/ctmp/s2lab/restore/voice
B=/home/wags/ctmp/spfy_build_linux32/src/cli
T=/home/wags/Documents/Speechify/en-US/tom
S=$V/summary.txt
date > $S
$P tom_restore_build.py $V/noop > $V/noop.log 2>&1
echo "noop: $(grep -c ': True' $V/noop.log) of 4 files equal to retail" >> $S
$P tom_restore_build.py $V/even_inert --gaps even --inert > $V/even_inert.log 2>&1
$P tom_restore_build.py $V/even --gaps even > $V/even.log 2>&1
$P tom_restore_build.py $V/all_inert --gaps all --inert > $V/all_inert.log 2>&1
$P tom_restore_build.py $V/all --gaps all > $V/all.log 2>&1
$B/spfy_vb_verify --vin $T/tom.vin --vdb $T/tom8.vdb --ref-vin $T/tom.vin > $V/verify_retail.log 2>&1
for n in even_inert even all_inert all; do
    $B/spfy_vb_verify --vin $V/$n/tomnoaa.vin --vdb $V/$n/tomnoaa8.vdb --ref-vin $T/tom.vin > $V/verify_$n.log 2>&1
    if diff <(grep -E "WARN|FAIL" $V/verify_retail.log) <(grep -E "WARN|FAIL" $V/verify_$n.log) > /dev/null; then w="warnings same as retail"; else w="WARNINGS DIFFER FROM RETAIL"; fi
    echo "$n verify: $(tail -1 $V/verify_$n.log); $w" >> $S
    ./restore_gate.sh $V/$n > $V/gate_$n.log 2>&1
    echo "$n gate 12: $(tail -1 $V/gate_$n.log)" >> $S
done
for n in all_inert all; do
    $P restore_gate2.py $V/$n --n 600 > $V/gate2_$n.log 2>&1
    echo "$n gate 600: $(grep 'sentences identical' $V/gate2_$n.log)" >> $S
done
$P tom16_restore_build.py $V/all > $V/all16.log 2>&1
echo "all 16 kHz: $(tail -1 $V/all16.log)" >> $S
$P pins_remap.py $V/live1 $V/all $V/live1/test_pins2.txt $V/all/test_pins2.txt >> $S 2>&1
echo done
