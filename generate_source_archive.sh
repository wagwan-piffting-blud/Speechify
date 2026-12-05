#!/usr/bin/env bash
# SOURCE backup of the repo as one .tar.gz (what generate_source_archive.bat did): spfy, reveng (tombwe included),
# installer, .github, viz, config, demos, doc, SpeechWorks, bin, the irreplaceable Tom inputs, top-level files and .git.
# The file list comes from git (tracked files plus new files that are not ignored), so ignored data such as
# reveng/spfy4/data, build output and the maintainer-local traces_master* answer keys never get in. Voice folders
# other than Tom's are not part of the source backup. Self-verifies by reading the archive back and checking
# sentinels; a failed run deletes its archive.
#   ./generate_source_archive.sh [BASE] [nogit]      (default BASE: ~/Speechify_source_<date>_<uuid>)
#   ./generate_source_archive.sh nogit
set -uo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT" || exit 1
command -v git >/dev/null || { echo "ERROR: git is required (the file list comes from git ls-files)" >&2; exit 1; }
LEVEL=6
if command -v crabz >/dev/null; then
    GZ=(crabz -o -)
elif command -v pigz >/dev/null; then
    GZ=(pigz "-$LEVEL" -c)
else
    GZ=(gzip "-$LEVEL" -c)
fi
STAMP="$(date +%Y%m%d)"
UUID="$(cat /proc/sys/kernel/random/uuid)"
PATHARG="${1:-}"
GITARG="${2:-}"
if [[ "${PATHARG,,}" == "nogit" ]]; then
    GITARG=nogit
    PATHARG=""
fi
if [[ -z "$PATHARG" ]]; then
    BASE="$HOME/Speechify_source_${STAMP}_${UUID}"
else
    BASE="$(cd "$(dirname "$PATHARG")" && pwd)/$(basename "${PATHARG%%.*}")"
fi
ARCHIVE="$BASE.tar.gz"
WITH_GIT=1
[[ "${GITARG,,}" == "nogit" ]] && WITH_GIT=0
TMPD="$(mktemp -d)"
LISTFILE="$TMPD/files.txt"
TARERR="$TMPD/tarerr.txt"
VERIFYLIST="$TMPD/verify.txt"
DIRS=(spfy reveng installer .github viz config demos doc SpeechWorks bin)
TOM=(en-US/tom/tom.vin en-US/tom/tom.vcf en-US/tom/tom8.vdb en-US/tom/tom8.pmindex en-US/tom/tom8.pmdata)

fail() {
    echo "ERROR: $1" >&2
    [[ -s "$TARERR" ]] && cat "$TARERR" >&2
    if [[ -e "$ARCHIVE" ]]; then
        rm -f "$ARCHIVE"
        echo "       The incomplete archive has been deleted." >&2
    fi
    rm -rf "$TMPD"
    exit 1
}

echo "Packaging Speechify SOURCE backup:"
echo "    $ARCHIVE"
echo "    compressor: ${GZ[*]}"
if (( WITH_GIT )); then echo "    git history: included"; else echo "    git history: EXCLUDED (nogit)"; fi
echo
for f in "${TOM[@]}"; do [[ -e "$f" ]] || echo "WARNING: irreplaceable input missing on disk: $f"; done
{
    # ':(glob)*' is the top-level files only. Paths deleted on disk but still in the index are skipped.
    git ls-files -z --cached --others --exclude-standard -- \
        "${DIRS[@]}" "${TOM[@]}" 'en-US/tom/*.xml' ':(glob)*' |
        sort -zu |
        while IFS= read -r -d '' f; do
            [[ -f "$f" || -L "$f" ]] && printf '%s\0' "$f"
        done
    (( WITH_GIT )) && printf '%s\0' .git
} > "$LISTFILE" || fail "git ls-files failed"
[[ -s "$LISTFILE" ]] || fail "git ls-files returned no files"
rm -f "$ARCHIVE"
tar -cf - --null -T "$LISTFILE" 2> "$TARERR" | "${GZ[@]}" > "$ARCHIVE"
st=("${PIPESTATUS[@]}")
(( st[1] == 0 )) || fail "compression failed (${GZ[0]} exit ${st[1]})"
[[ -s "$TARERR" ]] && fail "tar reported problems while reading the tree:"
echo "Verifying: reading the archive back ..."
tar -tzf "$ARCHIVE" > "$VERIFYLIST" 2> "$TARERR" || fail "self-verify could not read the archive back:"
for s in spfy_synth.c tom8.pmdata tom8.vdb voice_cloning/tombwe/; do
    grep -qiF "$s" "$VERIFYLIST" || fail "self-verify FAILED -- sentinel $s is missing from the archive"
done
if (( WITH_GIT )); then
    grep -qF ".git/HEAD" "$VERIFYLIST" || fail "self-verify FAILED -- .git/HEAD is missing from the archive"
fi
NFILES="$(wc -l < "$VERIFYLIST")"
echo
echo "Done."
echo "  $ARCHIVE  ($(stat -c %s "$ARCHIVE") bytes)"
echo "  self-verified: full decompress OK, $NFILES entries, all sentinels present."
rm -rf "$TMPD"
