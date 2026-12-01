#!/usr/bin/env bash
# Package the Speechify distribution (what generate_archive.bat did): bin, config, demos, doc, SpeechWorks and the
# top-level docs, plus every voice's .vin/.vdb/.vcf/.xml/README.md under the ll-CC language folders, as BASE.zip and
# BASE.7z (7-Zip, level 5).
#   ./generate_archive.sh [BASE]   (default: <repo>/Speechify)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
command -v 7z >/dev/null || { echo "ERROR: 7z not found (sudo apt install 7zip)" >&2; exit 1; }
LEVEL=5
if [[ -n "${1:-}" ]]; then
    BASE="$(cd "$(dirname "$1")" && pwd)/$(basename "${1%.*}")"
else
    BASE="$ROOT/Speechify"
fi

build() {
    local out="$1" fmt="$2"
    rm -f "$out"
    echo "Building $fmt archive ..."
    local top=()
    for f in bin config demos doc SpeechWorks BalRegisterVoice.bat LICENSE README.md SpeechifyUsersGuide.pdf \
             SWItts_UpdateHistory.txt vip_dicta.txt; do
        [[ -e "$f" ]] && top+=("$f")
    done
    7z a -t"$fmt" -mx="$LEVEL" -bd "$out" "${top[@]}" > /dev/null
    for d in ??-??/; do
        d="${d%/}"
        echo "  + voice files from $d"
        mapfile -t vf < <(find "$d" -mindepth 2 -maxdepth 2 -type f \
            \( -name '*.vin' -o -name '*.vdb' -o -name '*.vcf' -o -name '*.xml' -o -name 'README.md' -o -name '*.s215' -o -name '*.s2r' -o -name '*.pmdata' -o -name '*.pmindex' \))
        if (( ${#vf[@]} )); then
            7z a -t"$fmt" -mx="$LEVEL" -bd "$out" "${vf[@]}" > /dev/null
        fi
    done
}

echo "Packaging Speechify distribution:"
echo "    $BASE.zip"
echo "    $BASE.7z"
echo
build "$BASE.zip" zip
build "$BASE.7z" 7z
echo
echo "Done."
echo "  ZIP: $BASE.zip  ($(stat -c %s "$BASE.zip") bytes)"
echo "  7z : $BASE.7z  ($(stat -c %s "$BASE.7z") bytes)"
