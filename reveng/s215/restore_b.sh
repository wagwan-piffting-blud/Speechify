#!/bin/bash
# The restored Tom voice again from the second input folder (restore_b: the 27 gaps of restore/ plus those taken from
# ScanSoft / RealSpeak), with the same proofs as restore_all.sh. restore/voice/all is not touched.
#   ./restore_b.sh   -> /home/wags/ctmp/s2lab/restore_b/voice/all, proofs in restore_b/voice/summary.txt
set -u
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
export MTCUF_DATA=/home/wags/Documents/mtcuf/data
export S215_RST=/home/wags/ctmp/s2lab/restore_b
P=/home/wags/.venvs/speechify/bin/python
V=$S215_RST/voice
B=/home/wags/ctmp/spfy_build_linux32/src/cli
T=/home/wags/Documents/Speechify/en-US/tom
S=$V/summary.txt
mkdir -p $V
date > $S
$P tom_restore_build.py $V/all --gaps all > $V/all.log 2>&1
echo "all build: $(grep -E 'gaps kept|filler units' $V/all.log | tr '\n' ' ')" >> $S
$B/spfy_vb_verify --vin $T/tom.vin --vdb $T/tom8.vdb --ref-vin $T/tom.vin > $V/verify_retail.log 2>&1
$B/spfy_vb_verify --vin $V/all/tomnoaa.vin --vdb $V/all/tomnoaa8.vdb --ref-vin $T/tom.vin > $V/verify_all.log 2>&1
if diff <(grep -E "WARN|FAIL" $V/verify_retail.log) <(grep -E "WARN|FAIL" $V/verify_all.log) > /dev/null; then w="warnings same as retail"; else w="WARNINGS DIFFER FROM RETAIL"; fi
echo "all verify: $(tail -1 $V/verify_all.log); $w" >> $S
./restore_gate.sh $V/all > $V/gate_all.log 2>&1
echo "all gate 12: $(tail -1 $V/gate_all.log)" >> $S
$P restore_gate2.py $V/all --n 600 > $V/gate2_all.log 2>&1
echo "all gate 600: $(grep 'sentences identical' $V/gate2_all.log)" >> $S
$P tom16_restore_build.py $V/all > $V/all16.log 2>&1
echo "all 16 kHz: $(tail -1 $V/all16.log)" >> $S
cat $S
