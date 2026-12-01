#!/bin/bash
# The edge network trained on restored Tom's join table and kept as a file, for voices whose own table says nothing
# (see jc_net.py --apply-net). Same settings as retrain_voice.sh step 3.
#   ./edge_net_tom.sh
set -u
cd /home/wags/Documents/Speechify/reveng/s215
source tom_env.sh
V=/home/wags/ctmp/s2lab/restore/voice/all
O=/home/wags/ctmp/s2lab/s215model/edge_net
mkdir -p $O
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V
/home/wags/.venvs/speechify/bin/python jc_net.py --dim 32 --epochs 160 --save-net $O/tom_edge_net.pt --save $O/tom_check.npz > $O/train.log 2>&1
tail -n 5 $O/train.log | cut -c1-400
