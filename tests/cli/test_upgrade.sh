#!/usr/bin/env bash
# CLI regression tests for `bedoo upgrade` and the constraints check.
# Needs a running dev pod (`bin/bedoo dev up`) and an image built from this checkout.
#
# It creates its own database, fakes a release bump in this working tree
# (VERSION, the bedoo_base manifest, a migration script) and restores every
# file it touches on exit, also on failure. Run from anywhere:
#   tests/cli/test_upgrade.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BEDOO="$ROOT/bin/bedoo"
DB="${BEDOO_CLI_TEST_DB:-bedoo_cli_test}"
DB_R="${DB}_restored"
MANIFEST="$ROOT/addons/bedoo_base/__manifest__.py"
TOUCHED=(VERSION addons/bedoo_base/__manifest__.py requirements/bedoo.txt repos.yaml)

work="$(mktemp -d)"
fails=0
pass() { echo "ok   - $*"; }
fail() { echo "FAIL - $*"; fails=$((fails + 1)); }

for f in "${TOUCHED[@]}"; do
    mkdir -p "$work/orig/$(dirname "$f")"
    cp "$ROOT/$f" "$work/orig/$f"
done

current="$(tr -d '[:space:]' < "$ROOT/VERSION")"
bumped="${current%.*}.$(( ${current##*.} + 1 ))"
migration_dir="$ROOT/addons/bedoo_base/migrations/$bumped"
[[ ! -e "$migration_dir" ]] || { echo "refusing to run: $migration_dir already exists" >&2; exit 2; }

cleanup() {
    for f in "${TOUCHED[@]}"; do cp "$work/orig/$f" "$ROOT/$f"; done
    rm -rf "$migration_dir"
    rmdir "$ROOT/addons/bedoo_base/migrations" 2>/dev/null || true
    rm -rf "$work"
    for d in "$DB" "$DB_R"; do drop_db "$d"; done
    rm -f "$ROOT/backups/$DB"-*.zip
}
trap cleanup EXIT

# drop_db <db>: the database and its filestore (a leftover filestore breaks `db load`).
drop_db() {
    "$BEDOO" psql postgres -XAtqc "DROP DATABASE IF EXISTS \"$1\" WITH (FORCE)" >/dev/null 2>&1 || true
    podman exec bedoo-dev-odoo rm -rf -- "/var/lib/bedoo/filestore/$1" >/dev/null 2>&1 || true
}
restore() { for f in "${TOUCHED[@]}"; do cp "$work/orig/$f" "$ROOT/$f"; done; }
param() { "$BEDOO" psql "$DB" -XAtqc "SELECT value FROM ir_config_parameter WHERE key = '$1'"; }
db_version() { "$BEDOO" psql "${1:-$DB}" -XAtqc "SELECT latest_version FROM ir_module_module WHERE name = 'bedoo_base'"; }
db_present() { [[ "$("$BEDOO" psql postgres -XAtqc "SELECT 1 FROM pg_database WHERE datname = '$1'")" == 1 ]]; }

# expect_fail <name> <pattern> <command...>: the command fails and its output matches pattern.
expect_fail() {
    local name="$1" pattern="$2" out
    shift 2
    if out="$("$@" 2>&1)"; then
        fail "$name: succeeded, expected a refusal:"$'\n'"$(tail -5 <<<"$out")"
    elif grep -qE "$pattern" <<<"$out"; then
        pass "$name"
    else
        fail "$name: failed without the expected message /$pattern/:"$'\n'"$(tail -5 <<<"$out")"
    fi
}

echo "# creating $DB"
drop_db "$DB"
drop_db "$DB_R"
"$BEDOO" db init "$DB" >"$work/init.log" 2>&1 || { tail -20 "$work/init.log"; exit 1; }

# 1. A fresh database has a hash baseline: a dry run finds nothing to update.
out="$("$BEDOO" upgrade "$DB" --dry-run 2>&1)"
if grep -q "hash changed" <<<"$out"; then
    fail "dry run on a fresh database lists addons: $(grep 'hash changed' <<<"$out" | cut -c1-200)"
else
    pass "dry run on a fresh database: nothing to update"
fi

# 2. A release bump with a migration script: only bedoo_base updates, the script runs
#    with the old version, a backup is written, the version moves.
echo "$bumped" > "$ROOT/VERSION"
sed -i "s/\"version\": \"$current\"/\"version\": \"$bumped\"/" "$MANIFEST"
mkdir -p "$migration_dir"
cat > "$migration_dir/post-migrate.py" <<'PY'
def migrate(cr, version):
    cr.execute(
        "INSERT INTO ir_config_parameter (key, value) VALUES ('bedoo.cli_test_migration', %s)",
        (version,),
    )
PY
out="$("$BEDOO" upgrade "$DB" --dry-run 2>&1)"
if grep -qE "hash changed: bedoo_base\.$" <<<"$out"; then
    pass "dry run after the bump lists only bedoo_base"
else
    fail "dry run after the bump: $(grep -E 'hash changed|ERROR' <<<"$out" | cut -c1-200)"
fi
if "$BEDOO" upgrade "$DB" >"$work/up.log" 2>&1; then
    pass "upgrade to $bumped"
else
    fail "upgrade to $bumped:"$'\n'"$(tail -15 "$work/up.log")"
fi
if [[ "$(db_version)" == "$bumped" ]]; then pass "bedoo_base is at $bumped"; else fail "bedoo_base is at '$(db_version)'"; fi
if [[ "$(param bedoo.cli_test_migration)" == "$current" ]]; then
    pass "migration script ran with the old version $current"
else
    fail "migration parameter is '$(param bedoo.cli_test_migration)'"
fi
if compgen -G "$ROOT/backups/$DB-*.zip" >/dev/null; then pass "backup written before the upgrade"; else fail "no backup"; fi
if grep -qE ' (ERROR|CRITICAL) ' "$work/up.log"; then fail "ERROR lines in the upgrade log"; else pass "no ERROR lines in the upgrade log"; fi

# 3. Running it again changes nothing.
out="$("$BEDOO" upgrade "$DB" --no-backup --dry-run 2>&1)"
if grep -q "hash changed" <<<"$out"; then fail "second dry run still lists addons"; else pass "second run: nothing to update"; fi

# 3b. Restoring the pre-upgrade backup (bedoo_base $current) into this checkout ($bumped):
#     the clone is upgraded first, its migration runs, then the purge runs.
# compgen -G lists in directory order (random on some filesystems): sort.
pre_backup="$(compgen -G "$ROOT/backups/$DB-*.zip" | sort | head -1)"
if "$BEDOO" restore "$pre_backup" "$DB_R" >"$work/restore-old.log" 2>&1; then
    pass "restore of an older dump"
else
    fail "restore of an older dump:"$'\n'"$(tail -8 "$work/restore-old.log")"
fi
if [[ "$(db_version "$DB_R")" == "$bumped" ]]; then
    pass "older dump upgraded to $bumped during the restore"
else
    fail "restored dump is at '$(db_version "$DB_R")'"
fi
if grep -q "database.uuid: dump .* -> restored" "$work/restore-old.log"; then
    pass "purge ran on the restored clone"
else
    fail "no purge/uuid report in the restore log"
fi
drop_db "$DB_R"
"$BEDOO" backup "$DB" >"$work/backup-new.log" 2>&1 || fail "backup at $bumped:"$'\n'"$(tail -5 "$work/backup-new.log")"
new_backup="$(compgen -G "$ROOT/backups/$DB-*.zip" | sort | tail -1)"
echo "# pre-upgrade dump: ${pre_backup##*/}; $bumped dump: ${new_backup##*/}"
if [[ "$new_backup" == "$pre_backup" ]]; then
    fail "no new dump at $bumped:"$'\n'"$(cat "$work/backup-new.log")"$'\n'"$(ls -la --time-style=full-iso "$ROOT/backups")"
fi

# 4. Back to the real checkout = a downgrade for this database: refused.
restore
rm -rf "$migration_dir"
expect_fail "downgrade refused" "no downgrades" "$BEDOO" upgrade "$DB" --no-backup

# 4b. Restoring a dump newer than the checkout fails closed: no database is left behind.
expect_fail "restore of a newer dump refused" "no downgrades" "$BEDOO" restore "$new_backup" "$DB_R"
if db_present "$DB_R"; then fail "the refused restore left $DB_R behind"; else pass "the refused restore left no database"; fi

# 5. Image older than its inputs: refused.
echo "# cli test" >> "$ROOT/requirements/bedoo.txt"
expect_fail "stale image refused" "older than container/, setup/ or requirements/" "$BEDOO" upgrade "$DB" --no-backup
restore

# 6. Sources off their pins: refused.
sed -i '0,/- origin [0-9a-f]\{40\}/s//- origin 0000000000000000000000000000000000000000/' "$ROOT/repos.yaml"
expect_fail "sources off their pins refused" "repos.yaml pins 0{40}" "$BEDOO" upgrade "$DB" --no-backup
restore

# 7. Constraints: a package installed but not pinned fails setup/10-python.sh.
mkdir -p "$work/req"
cp "$ROOT"/requirements/*.txt "$work/req/"
sed -i '/^markdown2==/d' "$work/req/constraints.txt"
expect_fail "unpinned package fails the venv check" "not pinned in requirements/constraints.txt" \
    podman run --rm --user 0:0 \
        -v "$work/req:/opt/bedoo/requirements:ro" \
        -v "$ROOT/setup/10-python.sh:/opt/bedoo/setup/10-python.sh:ro" \
        localhost/bedoo:dev bash /opt/bedoo/setup/10-python.sh --dev
if podman run --rm --user 0:0 \
    -v "$ROOT/requirements:/opt/bedoo/requirements:ro" \
    -v "$ROOT/setup/10-python.sh:/opt/bedoo/setup/10-python.sh:ro" \
    localhost/bedoo:dev bash /opt/bedoo/setup/10-python.sh --dev >"$work/venv.log" 2>&1; then
    pass "the image's venv matches requirements/constraints.txt"
else
    fail "venv check on the real constraints:"$'\n'"$(tail -5 "$work/venv.log")"
fi

# The working tree is back as it was.
for f in "${TOUCHED[@]}"; do cp "$work/orig/$f" "$ROOT/$f"; done
echo
if (( fails )); then
    echo "$fails check(s) failed"
    exit 1
fi
echo "all checks passed"
