#!/bin/bash
# Unit labels for the clean clips in /home/wags/ctmp/s2lab/clean_extra (prep_new_clean.py), each in its voice's own
# unit numbering: the plain clean-clip decode (mtcuf wb_dense.py), as for the Wayback clips.
#   ./new_clean_decode.sh   -> clean_extra/{tom,donna}_dense/<stem>.json, summary printed
set -u
S=/home/wags/ctmp/s2lab
CE=$S/clean_extra
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
for w in tom donna; do
    if [ $w = tom ]; then V=$S/restore_b/voice/all; else V=$S/donna/voice; fi
    mkdir -p $CE/${w}_dense
    ( cd /home/wags/Documents/mtcuf && MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$CE/${w}_fa $P tools/wb_dense.py $CE/${w}_dense --fe $CE/${w}_fe --jobs 2 > $CE/${w}_dense/_decode.log 2>&1 )
    $P new_clean_summary.py $CE/${w}_dense
done
