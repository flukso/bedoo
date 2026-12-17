#!/usr/bin/env bash
# Check content against the git-ignored .bedoo-denylist (one term per line,
# case-insensitive fixed strings; blank lines and # comments ignored).
#
#   tools/check-denylist.sh --staged          added lines of the staged diff (pre-commit)
#   tools/check-denylist.sh PATH...           files or directory trees
#   tools/check-denylist.sh --image IMAGE     files inside a container image
#
# Environment: BEDOO_DENYLIST overrides the denylist path (e.g. in CI).
# Exit status: 0 clean (or no denylist), 1 hits found, 2 usage error.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DENYLIST="${BEDOO_DENYLIST:-$ROOT/.bedoo-denylist}"

usage() { sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
[[ $# -ge 1 ]] || usage

if [[ ! -f "$DENYLIST" ]]; then
    echo "check-denylist: no denylist at $DENYLIST, skipping check" >&2
    exit 0
fi

patterns="$(mktemp)"
trap 'rm -f "$patterns"' EXIT
# Strip comments, surrounding blanks and empty lines.
sed -e 's/#.*//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' "$DENYLIST" | grep -v '^$' > "$patterns" || true
if [[ ! -s "$patterns" ]]; then
    echo "check-denylist: denylist is empty, skipping check" >&2
    exit 0
fi

report() {
    echo "check-denylist: denylisted terms found:" >&2
    cat >&2
    exit 1
}

case "$1" in
    --staged)
        # Added lines only, prefixed with their file name.
        hits="$(git -C "$ROOT" diff --cached --no-color -U0 --diff-filter=ACMR \
            | awk '/^\+\+\+ /{ f = substr($0, 7); next } /^\+/{ print f ": " substr($0, 2) }' \
            | grep -iF -f "$patterns" || true)"
        # Also check the names of staged files.
        names="$(git -C "$ROOT" diff --cached --name-only --diff-filter=ACMR | grep -iF -f "$patterns" || true)"
        [[ -z "$hits$names" ]] || printf '%s\n' "$hits" "$names" | grep -v '^$' | report
        ;;
    --image)
        [[ $# -eq 2 ]] || usage
        hits="$(podman run --rm --entrypoint "" -i "$2" \
            sh -c 'grep -rIilF -f /dev/stdin / --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev 2>/dev/null' \
            < "$patterns" || true)"
        [[ -z "$hits" ]] || printf '%s\n' "$hits" | report
        ;;
    -*) usage ;;
    *)
        hits="$(grep -rIniF -f "$patterns" --exclude-dir=.git -- "$@" || true)"
        names="$(find "$@" -path '*/.git' -prune -o -print | grep -iF -f "$patterns" || true)"
        [[ -z "$hits$names" ]] || printf '%s\n' "$hits" "$names" | grep -v '^$' | report
        ;;
esac
echo "check-denylist: clean" >&2
