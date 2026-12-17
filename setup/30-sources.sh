#!/usr/bin/env bash
# Runs INSIDE a container (see `bedoo sources`): fetch Odoo and the OCA repos
# at the shas pinned in repos.yaml into /opt/bedoo/src (bind mount of ./src).
# Shallow (depth 1) and idempotent: re-runs `git reset --hard` to the pin.
# A repo with local changes makes the run fail (git-aggregator refuses dirty
# repos); pass --force to discard them.
set -euo pipefail

SRC="${BEDOO_SRC:-/opt/bedoo/src}"
REPOS="${BEDOO_REPOS:-/opt/bedoo/repos.yaml}"

command -v gitaggregate >/dev/null || { echo "30-sources: gitaggregate not found (is the venv on PATH?)" >&2; exit 1; }
[[ -f "$REPOS" ]] || { echo "30-sources: $REPOS not found" >&2; exit 1; }

mkdir -p "$SRC/oca"
cd "$SRC"
git config --global init.defaultBranch bedoo 2>/dev/null || true
[[ -n "${BEDOO_FORKS_URL:-}" ]] || { echo "30-sources: BEDOO_FORKS_URL is not set (see .env)" >&2; exit 1; }
# --expand-env: ${BEDOO_FORKS_URL} in repos.yaml (the owner of our OCA forks).
gitaggregate -c "$REPOS" --expand-env -j 4 --no-color "$@" aggregate

echo "30-sources: checked out:"
for d in "$SRC"/odoo "$SRC"/oca/*; do
    [[ -d "$d/.git" ]] && printf '  %-28s %s\n' "${d#"$SRC"/}" "$(git -C "$d" rev-parse HEAD)"
done
