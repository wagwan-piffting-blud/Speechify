#!/bin/bash
# Donna (CrysMara) for the learned 2.1.5 selector, step 1: a work folder on the UNCUT CrysMara build (every one of
# its 390,524 units still has audio), the decoder's data for it, and her 304 NOAA clips decoded against CrysMara's
# own units (her existing labels, dense/donna_v2, are in AT&T Crystal's numbering).
#   ./donna_setup.sh [JOBS=6]
# Output: /home/wags/ctmp/s2lab/donna/voice (links to crysmara_rebuild_list/rc/crysmara + mtcuf_data/),
#         /home/wags/ctmp/s2lab/dense/donna_cm_v1/<stem>.json (restartable: finished clips are skipped)
set -u
JOBS=${1:-6}
RC=/home/wags/ctmp/crysmara_rebuild_list/rc/crysmara
W=/home/wags/ctmp/s2lab/donna
V=$W/voice
mkdir -p $V /home/wags/ctmp/s2lab/dense/donna_cm_v1
for f in crysmara.vin crysmara8.vdb crysmara16.vdb crysmara.vcf; do
    [ -e $V/$f ] || ln -s $RC/$f $V/$f
done
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
if [ ! -f $V/mtcuf_data/units.bin ]; then
    MTCUF_DATA=/home/wags/Documents/mtcuf/data /home/wags/.venvs/speechify/bin/python restore_env.py $V --name crysmara > $W/1_env.log 2>&1 || { tail -5 $W/1_env.log; exit 1; }
fi
cat $W/1_env.log
export MTCUF_DATA=$V/mtcuf_data
export MTCUF_WAYBACK=/mnt/d/__crs/wayback_by_speaker/donna
cd /home/wags/Documents/mtcuf
/home/wags/.venvs/speechify/bin/python tools/wb_dense.py /home/wags/ctmp/s2lab/dense/donna_cm_v1 --fe /home/wags/ctmp/s2lab/swife/donna --jobs $JOBS > $W/2_dense.log 2>&1
echo "decode exit $?; $(ls /home/wags/ctmp/s2lab/dense/donna_cm_v1/*.json 2>/dev/null | wc -l) clips labelled"
tail -3 $W/2_dense.log
