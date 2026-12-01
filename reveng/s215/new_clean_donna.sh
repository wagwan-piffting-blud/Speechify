#!/bin/bash
# Donna's part of the WXN99 recording: the frame tracker finds the playback speed (the default probe fails on this
# recording), then the plain clean-clip decode runs at that speed; on Tom's part that gave labels 95% equal to
# answers known from the Wayback clips (the frame tracker's own labels: 79%).
#   ./new_clean_donna.sh  -> clean_extra/donna_dense_rho/wxn99_nearshore.json, summary printed
set -u
S=/home/wags/ctmp/s2lab
CE=$S/clean_extra
V=$S/donna/voice
P=/home/wags/.venvs/speechify/bin/python
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
rm -rf $CE/donna_dense_frame $CE/donna_dense_rho
mkdir -p $CE/donna_dense_frame $CE/donna_dense_rho
( cd /home/wags/Documents/mtcuf && MTCUF_MODE=frame MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$CE/donna_fa $P tools/wb_dense.py $CE/donna_dense_frame --fe $CE/donna_fe --jobs 1 > $CE/donna_dense_frame/_decode.log 2>&1 )
$P new_clean_summary.py $CE/donna_dense_frame
$P new_clean_rho.py $CE/donna_dense_frame $CE/rho_donna.json
( cd /home/wags/Documents/mtcuf && MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$CE/donna_fa $P tools/wb_dense.py $CE/donna_dense_rho --fe $CE/donna_fe --jobs 1 --rho-file $CE/rho_donna.json > $CE/donna_dense_rho/_decode.log 2>&1 )
$P new_clean_summary.py $CE/donna_dense_rho
