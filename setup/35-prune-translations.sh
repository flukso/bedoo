#!/usr/bin/env bash
# Remove Odoo/OCA translations of languages bedoo does not ship, from a source tree.
# Runs in the image build (stage prod-src), only for the prod image: the dev image
# bind-mounts the full checkout. Odoo ships each module in ~100 languages; the
# ones a Belgian company uses are a small fraction of the image size.
#
#   setup/35-prune-translations.sh <src dir> [lang ...]     default langs: nl fr de
#
# Keeps, in every i18n/ and i18n_extra/ directory:
#   - <lang>.po and <lang>_<REGION>.po for each kept language (nl_BE, fr_CA, de_CH, ...)
#   - the .pot templates
# English needs no file (it is the source language). Another language can still be
# activated in Odoo, but stays untranslated until the image keeps its files.
# Idempotent: safe to re-run.
set -euo pipefail

src="${1:?usage: $0 <src dir> [lang ...]}"
shift
langs=("$@")
(( ${#langs[@]} )) || langs=(nl fr de)
[[ -d "$src" ]] || { echo "ERROR: $src is not a directory" >&2; exit 2; }
for l in "${langs[@]}"; do
    [[ "$l" =~ ^[a-z]{2,3}$ ]] || { echo "ERROR: language '$l' is not a 2-3 letter code" >&2; exit 2; }
done
keep_re="^($(IFS='|'; echo "${langs[*]}"))(_[A-Z]{2})?\.po$"

before=$(du -s --apparent-size -m "$src" | cut -f1)
removed=0
while IFS= read -r -d '' f; do
    if [[ ! "$(basename "$f")" =~ $keep_re ]]; then
        rm -f -- "$f"
        removed=$((removed + 1))
    fi
done < <(find "$src" -type f -name '*.po' \( -path '*/i18n/*' -o -path '*/i18n_extra/*' \) -print0)
after=$(du -s --apparent-size -m "$src" | cut -f1)

# Sanity check: the kept languages are still there for a core module.
for l in "${langs[@]}"; do
    [[ -f "$src/odoo/addons/account/i18n/$l.po" ]] \
        || { echo "ERROR: $src/odoo/addons/account/i18n/$l.po missing after pruning" >&2; exit 1; }
done
echo "translations: kept ${langs[*]} (+ regional variants, .pot); removed $removed files, ${before} MB -> ${after} MB"
