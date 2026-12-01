#!/usr/bin/env bash
# Build MikeCraig from AT&T Mike's recordings and labels and check every shipped file against en-US/mikecraig.
#   ./rebuild.sh            every stage, into $WORK
#   ./rebuild.sh STAGE      start at STAGE, reusing what the earlier stages left in $WORK
# Stages: labels build pcm16 rc usage cut check. The generic steps run CrysMara's tools (en-US/crysmara/build_tools);
# README.md says which inputs are recorded and why.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
SHIP=$REPO/en-US/mikecraig
CRYS=$REPO/en-US/crysmara/build_tools
TEMPLATE=$REPO/en-US/crsmara

PY=${PY:-/home/wags/.venvs/speechify/bin/python}
CLI=${CLI:-/home/wags/ctmp/spfy_build_linux32/src/cli}
WORK=${WORK:-/home/wags/ctmp/mikecraig/work}
CORPUS=${CORPUS:-/home/wags/ctmp/mikecraig/corpus}
DAT=${DAT:-/home/wags/ctmp/att14/data/en_us/Mike/Mike.dat}
USAGE=${USAGE:-$HERE/data/usage_all.npz}

# The ICRD date in the shipped containers (2026-11-23); without it two builds differ in that field alone.
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-1795435200}
export OMP_NUM_THREADS=${OMP_NUM_THREADS:-20}

STAGES=(labels build pcm16 rc usage cut check)
START=${1:-labels}

stage_labels() {
    rm -rf "$WORK/tg"
    "$PY" "$HERE/dat2tg14.py" "$CORPUS" "$DAT" mike_ "$WORK/tg"
}

stage_build() {
    rm -rf "$WORK/n6b" && mkdir -p "$WORK/n6b"
    "$CLI/spfy_vb_build" --voice mikecraig --wav-dir "$CORPUS" --tg-dir "$WORK/tg" --out-dir "$WORK/n6b" \
        --template-vin "$TEMPLATE/crsmara.vin" --template-vdb "$TEMPLATE/crsmara8.vdb" \
        --own-trees --rvc-policy equal --syn-anchors both --dur-floor-pct 10 --dur-ceil-pct 99 \
        --f0 calibrated --k-best 16 --prsl-backoff 12 --prsl-gate bigram > "$WORK/n6b.log"
    tail -n 3 "$WORK/n6b.log"
}

# Each voice sits in a folder named after its stem: the tools take the stem from the folder name.
stage_pcm16() {
    rm -rf "$WORK/n6b/mikecraig" && mkdir -p "$WORK/n6b/mikecraig"
    "$PY" "$CRYS/vdb_pcm16.py" "$WORK/n6b/mikecraig8.vdb" "$CORPUS" "$WORK/n6b/mikecraig" mikecraig
    cp "$WORK/n6b/mikecraig.vin" "$WORK/n6b/mikecraig.vcf" "$WORK/n6b/mikecraig/"
}

stage_rc() {
    rm -rf "$WORK/rc/mikecraig" && mkdir -p "$WORK/rc/mikecraig"
    cp "$WORK/n6b/mikecraig/mikecraig.vin" "$WORK/n6b/mikecraig/mikecraig8.vdb" \
        "$WORK/n6b/mikecraig/mikecraig16.vdb" "$WORK/rc/mikecraig/"
    "$PY" "$TEMPLATE/build_tools/vb_shipvcf.py" --in "$WORK/n6b/mikecraig/mikecraig.vcf" \
        --out "$WORK/rc/mikecraig/mikecraig.vcf" --set MISSING_JOIN_COST=1
}

# The usage scan depends on the engine build that renders it, so the shipped cut uses the recorded set in data/.
# RESCAN=1 renders a new one into $WORK and cuts with that.
stage_usage() {
    if [[ -z ${RESCAN:-} && -f $USAGE ]]; then
        echo "recorded usage set: $USAGE"
        return
    fi
    USAGE=$WORK/usage_all.npz
    "$PY" "$CRYS/mara_usage.py" "$WORK/rc/mikecraig" "$USAGE" --workers 22
}

stage_cut() {
    [[ -f $USAGE ]] || USAGE=$WORK/usage_all.npz
    rm -rf "$WORK/cut" "$WORK/mikecraig" && mkdir -p "$WORK/cut" "$WORK/mikecraig"
    # 50 ms keeps the entry count under Speechify 3.0.5's signed 16-bit limit (30,595 against 35,985 unmerged)
    "$PY" "$CRYS/mara_cut2.py" "$WORK/rc/mikecraig" "$USAGE" "$WORK/cut" --merge-gap 50
    "$PY" "$CRYS/hash_prune.py" "$WORK/cut/mikecraig/mikecraig.vin" "$WORK/cut/mikecraig/keep.npy" \
        "$WORK/mikecraig/mikecraig.vin"
    cp "$WORK/cut/mikecraig/mikecraig8.vdb" "$WORK/cut/mikecraig/mikecraig16.vdb" "$WORK/mikecraig/"
    "$PY" "$TEMPLATE/build_tools/vb_shipvcf.py" --in "$WORK/rc/mikecraig/mikecraig.vcf" \
        --out "$WORK/mikecraig/mikecraig.vcf" --set name=MikeCraig --set gender=male
}

stage_check() {
    local out=$WORK/mikecraig bad=0 f
    "$CLI/spfy_vb_verify" --vin "$out/mikecraig.vin" --vdb "$out/mikecraig8.vdb" --expect-clean | tail -n 1
    "$PY" "$CRYS/vdb_overrun.py" "$out/mikecraig.vin" "$out/mikecraig8.vdb" | tail -n 1
    for f in mikecraig.vin mikecraig8.vdb mikecraig16.vdb mikecraig.vcf; do
        if [[ ! -f $SHIP/$f ]]; then
            echo "  not shipped $f"
            bad=1
        elif cmp -s "$out/$f" "$SHIP/$f"; then
            echo "  identical  $f"
        else
            echo "  DIFFERENT  $f"
            bad=1
        fi
    done
    [[ $bad == 0 ]] && echo "rebuild matches en-US/mikecraig byte for byte" || { echo "rebuild DIFFERS"; return 1; }
}

mkdir -p "$WORK"
run=0
for s in "${STAGES[@]}"; do
    [[ $s == "$START" ]] && run=1
    [[ $run == 1 ]] || continue
    echo "== $s ($(date +%T))"
    "stage_$s"
done
[[ $run == 1 ]] || { echo "unknown stage '$START'; one of: ${STAGES[*]}" >&2; exit 2; }
