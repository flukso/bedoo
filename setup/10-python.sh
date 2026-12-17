#!/usr/bin/env bash
# Python venv for Odoo 20 + bedoo extras. Runs inside the image build stage.
#   setup/10-python.sh         base: requirements/odoo.txt + requirements/bedoo.txt (without dev-only lines)
#   setup/10-python.sh --dev   add only the lines of requirements/bedoo.txt tagged "# dev-only"
#
# Every install is constrained by requirements/constraints.txt (the full pin list,
# transitive dependencies included), and the venv must contain nothing else: an
# unpinned package fails the build. BEDOO_UNLOCKED=1 skips both, which is how
# `bedoo lock` regenerates the constraints.
# Idempotent: safe to re-run.
set -euo pipefail

VENV=/opt/bedoo/venv
REQ=/opt/bedoo/requirements
PY="${VENV}/bin/python"

mode="${1:-base}"
tmp="$(mktemp -d)"
trap 'rm -rf "${tmp}"' EXIT

[[ -x "${PY}" ]] || python3 -m venv "${VENV}"

export PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

constraints=()
if [[ "${BEDOO_UNLOCKED:-}" != 1 ]]; then
    [[ -f "${REQ}/constraints.txt" ]] || { echo "ERROR: ${REQ}/constraints.txt missing (run 'bedoo lock')" >&2; exit 1; }
    constraints=(-c "${REQ}/constraints.txt")
fi

case "${mode}" in
    base)
        "${PY}" -m pip install "${constraints[@]}" --upgrade pip wheel setuptools
        grep -v '# dev-only' "${REQ}/bedoo.txt" > "${tmp}/bedoo.txt"
        "${PY}" -m pip install "${constraints[@]}" -r "${REQ}/odoo.txt" -r "${tmp}/bedoo.txt"
        ;;
    --dev)
        grep '# dev-only' "${REQ}/bedoo.txt" > "${tmp}/dev.txt" || true
        [[ -s "${tmp}/dev.txt" ]] && "${PY}" -m pip install "${constraints[@]}" -r "${tmp}/dev.txt"
        ;;
    *)
        echo "usage: $0 [--dev]" >&2
        exit 2
        ;;
esac

"${PY}" -m pip check

if (( ${#constraints[@]} )); then
    # Every installed distribution must be pinned, at that exact version.
    "${PY}" -m pip freeze --all | sort > "${tmp}/installed.txt"
    grep -E '^[A-Za-z0-9]' "${REQ}/constraints.txt" | sed 's/ *;.*//' | sort > "${tmp}/pinned.txt"
    # Compare normalized names (PEP 503: case, '_' and '.' are equivalent), versions as-is.
    norm() { awk -F'==' '{ n = tolower($1); gsub(/[._]/, "-", n); print n "==" $2 }' "$1" | sort; }
    if unpinned="$(comm -23 <(norm "${tmp}/installed.txt") <(norm "${tmp}/pinned.txt"))" && [[ -n "${unpinned}" ]]; then
        echo "ERROR: installed but not pinned in requirements/constraints.txt (run 'bedoo lock'):" >&2
        echo "${unpinned}" >&2
        exit 1
    fi
fi
