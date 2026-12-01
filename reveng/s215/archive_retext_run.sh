#!/bin/bash
# Phrase breaks put back into a voice's archive transcripts (archive_retext.py), then the front end and the word
# times again, and the front end's pauses against the recording's silences before and after.
#   ./archive_retext_run.sh donna|tom [TAG=r1] [JOBS=8] [--fix-words]
#   -> /home/wags/ctmp/s2lab/archive/<voice>_<TAG>{,_fe,_fa}; report in <voice>_<TAG>.txt
set -u
WHO=$1
TAG=${2:-r1}
J=${3:-8}
S=/home/wags/ctmp/s2lab
A=$S/archive
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
if [ $WHO = donna ]; then V=$S/donna/voice; else V=$S/restore_b/voice/all; fi
export S215_VD=$V MTCUF_DATA=$V/mtcuf_data
B=$A/${WHO}_all
N=$A/${WHO}_$TAG
R=$N.txt
echo "$(date +%H:%M:%S) start" > $R
$P archive_retext.py write $B ${B}_fa ${B}_fe $N ${4:-} >> $R 2>&1
echo "$(date +%H:%M:%S) text written" >> $R
find $N -name '*.txt' > $N.list
xargs -a $N.list $P /home/wags/Documents/Speechify/s2lab/tools/swi_fe_dump.py ${N}_fe --jobs $J 2>&1 | tail -n 1 | cut -c1-200 >> $R
echo "$(date +%H:%M:%S) front end done: $(ls ${N}_fe | wc -l) files" >> $R
$P archive_retext.py grids ${B}_fe ${B}_fa ${N}_fe $N ${N}_fa >> $R 2>&1
echo "$(date +%H:%M:%S) word times done; before:" >> $R
$P archive_retext.py check $B ${B}_fa ${B}_fe >> $R 2>&1
echo "after:" >> $R
$P archive_retext.py check $N ${N}_fa ${N}_fe >> $R 2>&1
echo "$(date +%H:%M:%S) done" >> $R
