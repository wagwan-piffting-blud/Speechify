# source this before retrain_voice.sh to train the learned 2.1.5 selector for Donna (CrysMara, uncut build):
#   source donna_env.sh; ./retrain_voice.sh /home/wags/ctmp/s2lab/donna/voice /home/wags/ctmp/s2lab/dense/donna_cm_v1 donna_v1
# 304 clips in all: learned targets train on the first 230 of the shuffled list (the selector on the same 230, with
# cross-fitted targets), weights tuned on the next 24, scored on the last 50.
# CrysMara's join table costs every listed pair 1.0, so her edge vectors come from the network trained on Tom's table
# (edge_net_tom.sh), run on her audio with her own feature scaling: real neighbours closer 82.2% of the time
# (Tom's scaling 74.0%; Tom on Tom 89.2%).
export S215_EDGE_NET=/home/wags/ctmp/s2lab/s215model/edge_net/tom_edge_net.pt
export S215_FE=/home/wags/ctmp/s2lab/swife/donna
export S215_TG=/home/wags/ctmp/s2lab/tgt/donna
export S215_CP=/home/wags/ctmp/s2lab/clip_pitch/donna
export S215_CLIPS=/mnt/d/__crs/wayback_by_speaker/donna
export S215_SPLIT=230,254,304
export S215_CHAIN_SPLIT="--train 230 --dev 24 --test 50 --eval-at 230"
