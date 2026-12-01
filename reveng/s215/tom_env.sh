# source this: points donna_census.py / rank_fit.py / path_fit.py at 2.1.5 Tom gold on the vendor tom voice.
#   TOM_ROWS=... overrides the gold file (default: pool-verifiable gold from tom_gold.py rows)
export S215_SPLIT_ROWS=/home/wags/ctmp/s215/tom/gold/tom_units_pv3.json
export DONNA_ROWS=${TOM_ROWS:-/home/wags/ctmp/s215/tom/gold/tom_units_pv3.json}
export S215_TEXT_DIR=/mnt/d/__crs/wayback_by_speaker/tom
export S215_MAP=/home/wags/ctmp/s215/tom/id_map.json
export TOM_VOICE=/home/wags/ctmp/s215/tom/voice/tom
export S215_PRUNE_THRESH=0.8
export S215_F0_EDGE_W=0.6
