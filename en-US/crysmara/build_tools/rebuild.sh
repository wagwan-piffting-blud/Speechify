#!/usr/bin/env bash
# Rebuild CrysMara from her recorded inputs and check every shipped file against en-US/crysmara, byte for byte.
#   ./rebuild.sh            every stage, into $WORK
#   ./rebuild.sh STAGE      start at STAGE, reusing what the earlier stages left in $WORK
# Stages: labels build pcm16 trees donna prosody map prsl rc cut check. Inputs are environment variables with the
# defaults below; README.md ("Inputs") says what each one is and where it came from.
# Experiments: VB_EXTRA="--er-giveback" adds builder options to the corpus build, LAST=rc stops after that stage.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
SHIP=$REPO/en-US/crysmara
TEMPLATE=$REPO/en-US/crsmara

PY=${PY:-/home/wags/.venvs/speechify/bin/python}
CLI=${CLI:-/home/wags/ctmp/spfy_build_linux32/src/cli}
WORK=${WORK:-/home/wags/ctmp/crysmara_rebuild}
CORPUS=${CORPUS:-/home/wags/ctmp/mara16/corpus_pk}
MFA_TG=${MFA_TG:-/home/wags/ctmp/mara16/tg}
DONNA_TRAIN=${DONNA_TRAIN:-/home/wags/ctmp/mara_native/dwb_train}
TEACHER=${TEACHER:-$HERE/data/att_trace.json}
USAGE=${USAGE:-$HERE/data/usage_all.npz}

# The ICRD date in the shipped containers (2026-11-02); without it two builds differ in that field alone.
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-1793620800}
export OMP_NUM_THREADS=${OMP_NUM_THREADS:-20}

STAGES=(labels build pcm16 trees donna prosody map prsl rc cut check)
START=${1:-labels}

stage_labels() {
    rm -rf "$WORK/tg"
    "$PY" "$HERE/dat2tg.py" "$CORPUS" "$MFA_TG" "$WORK/tg"
}

stage_build() {
    rm -rf "$WORK/n6b" && mkdir -p "$WORK/n6b"
    "$CLI/spfy_vb_build" --voice crysmara --wav-dir "$CORPUS" --tg-dir "$WORK/tg" --out-dir "$WORK/n6b" \
        --template-vin "$TEMPLATE/crsmara.vin" --template-vdb "$TEMPLATE/crsmara8.vdb" \
        --donor-trees --rvc-policy equal --syn-anchors both --dur-floor-pct 10 --dur-ceil-pct 99 \
        --f0 calibrated --k-best 16 --prsl-backoff 12 --prsl-gate bigram ${VB_EXTRA:-} > "$WORK/n6b.log"
    tail -n 3 "$WORK/n6b.log"
}

stage_pcm16() {
    rm -rf "$WORK/n6b/crysmara" && mkdir -p "$WORK/n6b/crysmara"
    "$PY" "$HERE/vdb_pcm16.py" "$WORK/n6b/crysmara8.vdb" "$CORPUS" "$WORK/n6b/crysmara" crysmara
    cp "$WORK/n6b/crysmara.vin" "$WORK/n6b/crysmara.vcf" "$WORK/n6b/crysmara/"
}

# Each voice sits in a folder named after its stem: the tools take the stem from the folder name.
stage_trees() {
    rm -rf "$WORK/n6c"
    "$PY" "$HERE/vin_transplant.py" "$WORK/n6b/crysmara" - - "$WORK/n6c/crysmara" crysmara \
        --keep-f0 --chunks f0tr,durt
}

stage_donna() {
    rm -rf "$WORK/dwb" && mkdir -p "$WORK/dwb"
    "$CLI/spfy_vb_build" --voice dwb --wav-dir "$DONNA_TRAIN" --tg-dir "$DONNA_TRAIN" --out-dir "$WORK/dwb" \
        --template-vin "$TEMPLATE/crsmara.vin" --template-vdb "$TEMPLATE/crsmara8.vdb" \
        --own-trees --f0 calibrated --f0-slope 0.0964 --f0-offset 111.98 --no-join > "$WORK/dwb.log"
    tail -n 3 "$WORK/dwb.log"
}

stage_prosody() {
    rm -rf "$WORK/t2a"
    "$PY" "$HERE/vin_transplant.py" "$WORK/n6c/crysmara" - - "$WORK/t2a/crysmara" crysmara \
        --donor "$WORK/dwb/dwb.vin" --keep-f0 --chunks f0tr,durt
}

stage_map() {
    "$PY" "$HERE/n6_map.py" "$WORK/n6c/crysmara" "$CORPUS" "$WORK/n6c_map.json"
}

stage_prsl() {
    rm -rf "$WORK/tf"
    "$PY" "$HERE/n6_prsl.py" "$WORK/t2a/crysmara" "$WORK/n6c_map.json" "$WORK/tf/crysmara" --mode front \
        --min 2 --dur-guard 1.0 --teacher "$TEACHER" --donna-weight 3 --env SPFY_FE_INLINE_PAU_LEGACY=1
}

stage_rc() {
    rm -rf "$WORK/rc"
    "$PY" "$HERE/mara_rc.py" "$WORK/tf/crysmara" "$WORK/rc" "$SHIP/crysmara.s2m" "$SHIP/crysmara.s2x" --miss 1
}

stage_cut() {
    rm -rf "$WORK/cut" "$WORK/crysmara" && mkdir -p "$WORK/cut" "$WORK/crysmara"
    "$PY" "$HERE/mara_cut2.py" "$WORK/rc/crysmara" "$USAGE" "$WORK/cut"
    "$PY" "$HERE/hash_prune.py" "$WORK/cut/crysmara/crysmara.vin" "$WORK/cut/crysmara/keep.npy" \
        "$WORK/crysmara/crysmara.vin"
    cp "$WORK/cut/crysmara/crysmara8.vdb" "$WORK/cut/crysmara/crysmara16.vdb" "$WORK/crysmara/"
    cp "$WORK/rc/crysmara/crysmara.s2m" "$WORK/rc/crysmara/crysmara.s2x" "$WORK/crysmara/"
    "$PY" "$TEMPLATE/build_tools/vb_shipvcf.py" --in "$WORK/rc/crysmara/crysmara.vcf" \
        --out "$WORK/crysmara/crysmara.vcf" --set name=CrysMara
}

stage_check() {
    local out=$WORK/crysmara bad=0 f
    "$CLI/spfy_vb_verify" --vin "$out/crysmara.vin" --vdb "$out/crysmara8.vdb" --expect-clean | tail -n 1
    "$PY" "$HERE/vdb_overrun.py" "$out/crysmara.vin" "$out/crysmara8.vdb" | tail -n 1
    for f in crysmara.vin crysmara8.vdb crysmara16.vdb crysmara.vcf crysmara.s2m crysmara.s2x; do
        if cmp -s "$out/$f" "$SHIP/$f"; then
            echo "  identical  $f"
        else
            echo "  DIFFERENT  $f"
            bad=1
        fi
    done
    [[ $bad == 0 ]] && echo "rebuild matches en-US/crysmara byte for byte" || { echo "rebuild DIFFERS"; return 1; }
}

mkdir -p "$WORK"
run=0
for s in "${STAGES[@]}"; do
    [[ $s == "$START" ]] && run=1
    [[ $run == 1 ]] || continue
    echo "== $s ($(date +%T))"
    "stage_$s"
    # LAST=STAGE: stop after it (an experimental build that is not meant to match the shipped files)
    [[ $s == "${LAST:-}" ]] && break
done
[[ $run == 1 ]] || { echo "unknown stage '$START'; one of: ${STAGES[*]}" >&2; exit 2; }
