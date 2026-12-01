#!/bin/bash
# How long a text takes in stock mode and in learned 2.1.5 mode, and whether the two builds given choose the same
# units.   ./s215_time.sh TEXT_FILE [BUILD_DIR ...]      (default build: /home/wags/ctmp/spfy_build_linux32)
set -u
TXT=$1
shift
T=/home/wags/Documents/Speechify/en-US/tom
M=/home/wags/ctmp/s2lab/s215model/tom.s215
W=$(mktemp -d)
[ $# -eq 0 ] && set -- /home/wags/ctmp/spfy_build_linux32
i=0
for BD in "$@"; do
    i=$((i + 1))
    B=$BD/src/cli/spfy_synth
    a=$(date +%s.%N)
    $B -f $TXT $T/tom.vin $T/tom8.vdb $T/tom.vcf $W/stock$i.wav > /dev/null 2>&1
    b=$(date +%s.%N)
    SPFY_S215_MODEL=$M SPFY_S215_DUMP=$W/dump$i.txt $B -f $TXT $T/tom.vin $T/tom8.vdb $T/tom.vcf $W/s215_$i.wav > $W/log$i.txt 2>&1
    c=$(date +%s.%N)
    echo "$BD: stock $(echo "$b - $a" | bc | cut -c1-6) s, learned mode $(echo "$c - $b" | bc | cut -c1-6) s, $(wc -l < $W/dump$i.txt) half-phones, audio $(grep -o '([0-9.]* s)' $W/log$i.txt | tail -1)"
    if [ $i -gt 1 ]; then
        cmp -s $W/dump1.txt $W/dump$i.txt && echo "   same units as the first build" || echo "   UNITS DIFFER from the first build"
        cmp -s $W/s215_1.wav $W/s215_$i.wav && echo "   same audio as the first build" || echo "   AUDIO DIFFERS from the first build"
    fi
done
rm -rf $W
