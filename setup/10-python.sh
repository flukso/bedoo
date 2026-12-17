#!/usr/bin/env bash
# Python venv for Odoo 20 + bedoo extras. Runs inside the image build.
#   setup/10-python.sh         base: requirements/odoo.txt + requirements/bedoo.txt (without dev-only lines)
#   setup/10-python.sh --dev   add only the lines of requirements/bedoo.txt tagged "# dev-only"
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

case "${mode}" in
    base)
        "${PY}" -m pip install --upgrade pip wheel setuptools
        grep -v '# dev-only' "${REQ}/bedoo.txt" > "${tmp}/bedoo.txt"
        "${PY}" -m pip install -r "${REQ}/odoo.txt" -r "${tmp}/bedoo.txt"
        ;;
    --dev)
        grep '# dev-only' "${REQ}/bedoo.txt" > "${tmp}/dev.txt" || true
        [[ -s "${tmp}/dev.txt" ]] && "${PY}" -m pip install -r "${tmp}/dev.txt"
        ;;
    *)
        echo "usage: $0 [--dev]" >&2
        exit 2
        ;;
esac

"${PY}" -m pip check
