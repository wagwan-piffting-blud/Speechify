#!/bin/bash
# Engine output of a built voice against retail Tom, sentence by sentence (stock spfy, 8 kHz).
#   ./restore_gate.sh VOICE_DIR [NAME]     prints, per sentence, identical / DIFFERS and the unit counts line
set -u
B=/home/wags/ctmp/spfy_build_linux32/src/cli
T=/home/wags/Documents/Speechify/en-US/tom
D=$1
N=${2:-tomnoaa}
W=$(mktemp -d)
i=0
same=0
while IFS= read -r text; do
    [ -z "$text" ] && continue
    i=$((i + 1))
    $B/spfy_synth $T/tom.vin $T/tom8.vdb $T/tom.vcf "$text" $W/a$i.wav > $W/a$i.log 2>&1
    $B/spfy_synth $D/$N.vin $D/${N}8.vdb $D/$N.vcf "$text" $W/b$i.wav > $W/b$i.log 2>&1
    if cmp -s $W/a$i.wav $W/b$i.wav; then
        same=$((same + 1))
    else
        echo "DIFFERS: $text"
        echo "   retail: $(grep -o 'wrote.*' $W/a$i.log | cut -d: -f2- | cut -c1-110)"
        echo "   built : $(grep -o 'wrote.*' $W/b$i.log | cut -d: -f2- | cut -c1-110)"
    fi
done <<'TEXTS'
Here is the extended forecast for southeast Virginia.
Now the extended forecast.
Monday, partly cloudy with a chance of showers. Highs in the mid fifties.
Tonight, mostly clear. Lows around forty. Northwest winds ten to fifteen miles an hour.
The National Weather Service in Wakefield has issued a severe thunderstorm warning.
Doppler radar indicated a severe thunderstorm capable of producing quarter size hail.
Wednesday night, rain likely. Chance of rain seventy percent.
A small craft advisory remains in effect until six PM this evening.
Temperature fifty two degrees. Humidity ninety percent. Barometric pressure thirty point one five inches and steady.
The quick brown fox jumps over the lazy dog.
Please call me back at five five five, one two one two, before noon on Thursday the eleventh.
Sunday through Tuesday, sunny and warmer with highs in the upper seventies.
TEXTS
echo "$same of $i sentences identical to retail Tom"
rm -rf $W
