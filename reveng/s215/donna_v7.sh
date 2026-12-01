#!/bin/bash
# Clean CrysMara v7 ("donna_v7"):
#   1. Un-clipped female archive pitch (--floor 95 --ceil 360 on all 2,216 donna_a2 clips -> clip_pitch/donna_all_cc360,
#      fixing the 255 Hz ceiling that clipped Donna's 265-290 Hz peaks on "The National" and "transmitted")
#   2. Prosody-settled archive pool (donna_a2_w3_pool): merges donna_w3as_dense_clean vote labels + confirmed >=4-hp
#      runs from donna_a2_dense (331k labels, including Real 2.1.5 Donna's "The National Weather Service", "transmitted",
#      "request", "hazardous"), settled against clean clips via 22-worker dense_settle_conflicts.py
#   3. Clean pins_v7 (includes held-back pins; removes the low 199448..199451 "the ^ national" pin and the phrase-final
#      226248..226257 "Johnson." stamped onto mid-sentence "the Wisconsin emergency"), trained 1x in target_probe (--dedup-x-pins)
#   4. --reprice-flat-jt: keeps CrysMara's 5.12M diphone join graph (preserving natural el-w-ao 281716..281721 in "Milwaukee",
#      s-ah 82656..82659 in "Sullivan", and 12-hp k-aa-n-s-ix-n 242476..242487 in "Wisconsin") while replacing dummy 1.000
#      hash costs with real jc_net spectral+F0 join costs
#   5. f0Gain=1.22 + wF=0.80 (5-dim pitch/dur target term) + wLow=1.6 baked into crysmara.s215 with 0-ULP C parity
set -euo pipefail
TAG=${1:-donna_v7}
COPIES=${2:-5}
S=/home/wags/ctmp/s2lab
A=$S/archive
V=${DONNA_V:-$S/donna/voice}
B=$S/s215model/donna_v3
O=$S/s215model/$TAG
PINS_SRC=$S/pins/donna
PINS=$S/pins/donna_v7
CLEAN_EXTRA=$S/clean_extra/donna_root
POOL_RAW=$A/donna_a2_w3_raw
POOL=$A/donna_a2_w3_pool
CP_EXTRA=$S/clip_pitch/donna_all_cc360
P=/home/wags/.venvs/speechify/bin/python

cd /home/wags/Documents/Speechify/reveng/s215
if [ -e "$O" ] || [ -e "$A/${TAG}_fe" ]; then echo "tag $TAG is already in use"; exit 1; fi
source tom_env.sh
source donna_env.sh
export S215_FE=$S/swife/donna_b S215_TG=$S/tgt/donna_b S215_CP=$S/clip_pitch/donna_b S215_CLIPS=$S/donna/clips_b
export MTCUF_DATA=$V/mtcuf_data S215_VD=$V S215_DENSE=$S/dense/donna_cm_b2_alts S215_ACOUSTIC=$V/acoustic.npy

mkdir -p "$O/props" "$O/chain" "$O/golden" "$A/${TAG}_fe" "$A/${TAG}_dense" "$A/${TAG}_tgt"
step() { echo "$(date +%H:%M:%S) $1" | tee -a "$O/steps.txt"; }
fail() { step "FAILED: $1"; exit 1; }

# 0a. Un-clipped female archive pitch (95..360 Hz, two-tracker creak-filtered) across all donna_a2 archive clips
if [ ! -f "$CP_EXTRA/_map.json" ]; then
    step "0a extracting un-clipped female archive pitch (95..360 Hz) -> $CP_EXTRA"
    S215_VD=$V MTCUF_DATA=$V/mtcuf_data $P archive_pitch.py "$A/donna_a2_fe" "$A/donna_a2_dense" "$A/donna_all_fa" "$CP_EXTRA" \
        --map "$S/clip_pitch/donna_b/_map.json" --floor 95 --ceil 360 --procs 22 > "$O/0a_pitch.log" 2>&1 || fail "archive_pitch"
fi

# 0b. Merge donna_w3as_dense_clean + confirmed >=4-hp runs from donna_a2_dense, then settle conflicts on audio
if [ ! -d "$POOL" ] || [ "$(ls "$POOL"/*.json 2>/dev/null | wc -l)" -lt 1500 ]; then
    step "0b building merged archive pool ($POOL_RAW) and settling clean conflicts -> $POOL"
    rm -rf "$POOL_RAW" "$POOL"
    mkdir -p "$POOL_RAW"
    $P - << 'PYEOF' >> "$O/steps.txt"
import json
from pathlib import Path

S = Path("/home/wags/ctmp/s2lab/archive")
a2_d, a2_fe = S / "donna_a2_dense", S / "donna_a2_fe"
w3_d, w3_fe = S / "donna_w3as_dense_clean", S / "donna_w1_fe"
out = S / "donna_a2_w3_raw"

n_clips = n_w3 = n_a2 = 0
for f in sorted(a2_d.glob("*.json")):
    stem = f.stem
    if not (a2_fe / f"{stem}.fe").exists():
        continue
    d = json.loads(f.read_text())
    pos = d["positions"]
    # Keep only contiguous same-recording runs of >= 4 half-phones (or conf >= 5.0 confirmed runs) from donna_a2_dense
    m = len(pos)
    keep_a2 = [False] * m
    i = 0
    while i < m:
        u0 = pos[i]["unit"]
        c0 = pos[i].get("conf", 0.0)
        if u0 >= 0 and c0 >= 4.0 and c0 < 50:
            j = i + 1
            while j < m and pos[j]["unit"] == u0 + (j - i) and pos[j].get("conf", 0.0) >= 4.0 and pos[j].get("conf", 0.0) < 50:
                j += 1
            if (j - i) >= 4 or c0 >= 5.0:
                for k in range(i, j):
                    keep_a2[k] = True
            i = j
        else:
            i += 1
    w3_map = {}
    wf = w3_d / f"{stem}.json"
    if wf.exists() and (w3_fe / f"{stem}.fe").exists():
        dw = json.loads(wf.read_text())
        if dw["n_phones"] == d["n_phones"]:
            w3_map = {(q["p"], q["h"]): q for q in dw["positions"] if q["unit"] >= 0 and q.get("conf", 0.0) >= 1.0}
    used = 0
    for idx, q in enumerate(pos):
        wq = w3_map.get((q["p"], q["h"]))
        if wq is not None:
            q["unit"], q["conf"] = wq["unit"], wq["conf"]
            n_w3 += 1
            used += 1
        elif keep_a2[idx]:
            n_a2 += 1
            used += 1
        else:
            q["unit"], q["conf"] = -1, 0.0
    if used > 0:
        (out / f.name).write_text(json.dumps(d))
        n_clips += 1
print(f"donna_a2_w3_raw: {n_clips} clips, {n_w3} vote hp + {n_a2} confirmed a2 run hp = {n_w3 + n_a2} total")
PYEOF
    S215_VD=$V MTCUF_DATA=$V/mtcuf_data MTCUF_WAYBACK=$A/donna_all_fa MTCUF_MODE=frame RUN_SHIFT_MS=-36 \
        $P dense_settle_conflicts.py "$S/dense/donna_cm_b2_alts" "$S/swife/donna_b" "$POOL_RAW" "$A/donna_a2_fe" "$POOL" \
        --train 230 --procs 4 > "$O/0b_settle.log" 2>&1 || fail "dense_settle_conflicts"
    tail -n 2 "$O/0b_settle.log" >> "$O/steps.txt"
fi

# 0c. Build clean pins/donna_v7 (merge dense + test_dense; drop the 2 mis-contextualized pin words)
rm -rf "$PINS"
mkdir -p "$PINS/dense" "$PINS/fe" "$PINS/txt" "$PINS/tgt"
$P - << 'PYEOF' >> "$O/steps.txt"
import json, re, shutil
from pathlib import Path

src = Path("/home/wags/ctmp/s2lab/pins/donna")
dst = Path("/home/wags/ctmp/s2lab/pins/donna_v7")
kept = 0
for sub in ("dense", "test_dense"):
    for f in sorted((src / sub).glob("*.json")):
        stem = f.stem
        txt_p, fe_p = src / "txt" / f"{stem}.txt", src / "fe" / f"{stem}.fe"
        if not (txt_p.exists() and fe_p.exists()):
            continue
        t_raw = txt_p.read_text().strip()
        if not t_raw or t_raw[-1] not in ".!?" or "<" in t_raw:
            continue
        d = json.loads(f.read_text())
        if stem == "ef_national_20261014_071750":
            # Drop low 199448..199451 (f0=123..128) on sentence-initial "The" before "National"
            for q in d["positions"]:
                if q["unit"] in (199448, 199449, 199450, 199451):
                    q["unit"], q["conf"] = -1, 0.0
        elif stem == "ef_wisconsin_20261015_132122":
            # Drop phrase-final 226248..226257 ("Johnson.") stamped onto mid-sentence word 10 ("the Wisconsin emergency")
            fe_t = fe_p.read_text()
            p0 = 0
            for k_w, tok in enumerate(re.findall(r"<[^>]*>", fe_t)):
                ph = re.findall(r"([a-z]+)\(p", tok)
                if not ph: continue
                w = tok[1:].split()[0].lower()
                if k_w == 10 and w == "wisconsin":
                    bad_p = set(range(p0, p0 + len(ph)))
                    for q in d["positions"]:
                        if q["p"] in bad_p:
                            q["unit"], q["conf"] = -1, 0.0
                p0 += len(ph)
        if any(q["unit"] >= 0 for q in d["positions"]):
            (dst / "dense" / f.name).write_text(json.dumps(d))
            shutil.copy2(txt_p, dst / "txt" / txt_p.name)
            shutil.copy2(fe_p, dst / "fe" / fe_p.name)
            kept += 1
print(f"pins/donna_v7: {kept} clean punctuated pin clips prepared")
PYEOF
$P slot_targets.py "$PINS/tgt" --fe "$PINS/fe" --texts "$PINS/txt" --threads 8 > "$PINS/tgt.log" 2>&1

step "1 extra set: settled archive ($POOL) + WXN99 + clean pins x $COPIES"
for f in "$POOL"/*.json; do
    b=$(basename "$f" .json)
    [ -f "$A/donna_a2_fe/$b.fe" ] || continue
    [ -f "$A/donna_a2_tgt/$b.npy" ] || continue
    ln -s "$f" "$A/${TAG}_dense/$b.json"
    ln -s "$A/donna_a2_fe/$b.fe" "$A/${TAG}_fe/$b.fe"
    ln -s "$A/donna_a2_tgt/$b.npy" "$A/${TAG}_tgt/$b.npy"
done

for R in "$PINS" "$CLEAN_EXTRA"; do
    mkdir -p "$R/tgt"
    [ -s "$R/tgt.log" ] || $P slot_targets.py "$R/tgt" --fe "$R/fe" --texts "$R/txt" --threads 8 > "$R/tgt.log" 2>&1
    n=1
    [ "$R" = "$PINS" ] && n=$COPIES
    for f in "$R"/dense/*.json; do
        b=$(basename "$f" .json)
        [ -f "$R/tgt/$b.npy" ] || continue
        for k in $(seq 1 $n); do
            ln -s "$f" "$A/${TAG}_dense/x_${b}_$k.json"
            ln -s "$R/fe/$b.fe" "$A/${TAG}_fe/x_${b}_$k.fe"
            ln -s "$R/tgt/$b.npy" "$A/${TAG}_tgt/x_${b}_$k.npy"
        done
    done
done
step "   $(ls "$A/${TAG}_dense" | wc -l) extra clips ($(ls "$A/${TAG}_dense" | rg -c '^x_' || true) x_ clips)"

cp "$B/jc_net.npz" "$O/"
cp "$B"/props/*.txt "$B/props/unit_props.npy" "$B/props/names.json" "$B/props/voiced_f0.flag" "$O/props/"
rm -f "$O/props/sd.npy"

EXTRA="$A/${TAG}_fe,$A/${TAG}_dense,$A/${TAG}_tgt,1.0"
PAR_F0='{"num_leaves": 95, "min_data_in_leaf": 30, "lambda_l2": 2.0, "cat_smooth": 10.0, "cat_l2": 10.0, "learning_rate": 0.09}'
POPTS="--trees 1200 --f0-trees 1200 --all-folds --no-rank-eval --voiced-f0 --only-props 3 --fast-only --base $B/props --edge-props $O/jc_net.npz --edge-dims 12 --more-props
       --audio-labels $S/clip_pitch/donna_b --extra-audio $CP_EXTRA --max-extra-audio 0 --dedup-x-pins --save $O/props --extra $EXTRA --f0-stop 55"

step "2 pitch targets (un-clipped 360 Hz female F0 + settled archive + 1x pins, all folds)"
$P target_probe.py $POPTS --f0-params "$PAR_F0" > "$O/4_props.log" 2>&1 || fail "target_probe"

W='{"bL": -1.45, "cw": 0.88, "f0Gain": 1.34, "jtb": 0.72, "jtc": 3.95, "wE": 1.90, "wF": 0.75, "wFree": 1.15, "wJ": 0.70, "wLow": 2.2, "wLowFree": 1.10, "wLowVoiced": 0.7, "wP": 0.65, "wT": 0.30, "wU": 0.80}'
CHAIN="--train 230 --dev 24 --test 50 --eval-at 230 --k 300 --lists --targets $S215_TG --negs all --max-negs 56 --entry lambdarank --join-net $O/jc_net.npz
       --jt --reprice-flat-jt --f0-gain 1.34 --curve --unit --pair --m-unlisted 20 --p-unlisted 24 --target-term --fast --pair-keep 8 --procs 22 --weak-joins 0.0 --breaks --no-diag --no-stock --props $O/props
       --extra $EXTRA --extra-skip stay --per-clip 160 --extra-unit-cap 16"

step "3 selector + golden export"
$P tom_chain.py $CHAIN --save "$O/chain" --golden "$O/golden" --golden-clips 3 --golden-weights "$W" > "$O/5_chain.log" 2>&1 || fail "tom_chain"
rm -f "$O/chain/entry_X.npz"

step "4 pack + C parity verification"
$P s215_pack.py model "$O/golden" "$O/chain" "$O/props" "$O/crysmara.s215" > "$O/7_pack.log" 2>&1 || fail "pack model"
$P s215_pack.py gold "$O/golden" >> "$O/7_pack.log" 2>&1 || fail "pack gold"
/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_s215_check "$O/crysmara.s215" --fe "$S215_FE" "$O"/golden/*.gold > "$O/8_check.txt" 2>&1 || fail "check"
step "done"
tail -n 5 "$O/8_check.txt"
