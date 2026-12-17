#!/usr/bin/env bash
# Host-side: ensure .env exists and is complete, then render run/odoo.conf from
# config/odoo.conf.tmpl + .env (+ config/company/${BEDOO_COMPANY}.conf).
# Idempotent: existing values in .env are never changed.
#
# Usage: setup/40-config.sh [--quiet]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.env"
ENV_EXAMPLE="$ROOT/.env.example"
TEMPLATE="$ROOT/config/odoo.conf.tmpl"
OUT="$ROOT/run/odoo.conf"

quiet=0
[[ "${1:-}" == "--quiet" ]] && quiet=1
say() { (( quiet )) || echo "40-config: $*" >&2; }
die() { echo "40-config: ERROR: $*" >&2; exit 1; }

command -v python3 >/dev/null || die "python3 is required on the host"
command -v openssl >/dev/null || die "openssl is required on the host"
umask 077

# --- .env --------------------------------------------------------------------
if [[ ! -f "$ENV_FILE" ]]; then
    [[ -f "$ENV_EXAMPLE" ]] || die "missing $ENV_EXAMPLE"
    cp "$ENV_EXAMPLE" "$ENV_FILE"
    say "created .env from .env.example"
fi
chmod 600 "$ENV_FILE"

# Value of KEY in .env ("" if absent). Plain KEY=VALUE lines, optional quotes.
env_get() {
    local line
    line="$(grep -E "^[[:space:]]*$1=" "$ENV_FILE" | tail -n1 || true)"
    line="${line#*=}"
    line="${line%\"}"; line="${line#\"}"
    line="${line%\'}"; line="${line#\'}"
    printf '%s' "$line"
}

# Set KEY=VALUE in .env: replace an existing (empty) line or append.
env_set() {
    local key="$1" value="$2" tmp
    if grep -qE "^[[:space:]]*$key=" "$ENV_FILE"; then
        tmp="$(mktemp "$ENV_FILE.XXXXXX")"
        awk -v k="$key" -v v="$value" '
            $0 ~ "^[[:space:]]*" k "=" { print k "=" v; next } { print }
        ' "$ENV_FILE" > "$tmp"
        cat "$tmp" > "$ENV_FILE"
        rm -f "$tmp"
    else
        printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
    fi
}

# Add variables that exist in .env.example but not yet in .env (with defaults).
if [[ -f "$ENV_EXAMPLE" ]]; then
    while IFS= read -r line; do
        [[ "$line" =~ ^([A-Z_][A-Z0-9_]*)= ]] || continue
        key="${BASH_REMATCH[1]}"
        if ! grep -qE "^[[:space:]]*$key=" "$ENV_FILE"; then
            printf '%s\n' "$line" >> "$ENV_FILE"
            say "added $key to .env"
        fi
    done < "$ENV_EXAMPLE"
fi

if [[ -z "$(env_get BEDOO_DB_PASSWORD)" ]]; then
    env_set BEDOO_DB_PASSWORD "$(openssl rand -hex 24)"
    say "generated BEDOO_DB_PASSWORD"
fi
if [[ -z "$(env_get BEDOO_ADMIN_PASSWD)" ]]; then
    env_set BEDOO_ADMIN_PASSWD "$(openssl rand -hex 24)"
    say "generated BEDOO_ADMIN_PASSWD"
fi
if [[ -z "$(env_get BEDOO_INSTANCE_ID)" ]]; then
    env_set BEDOO_INSTANCE_ID "$(python3 -c 'import uuid; print(uuid.uuid4())')"
    say "generated BEDOO_INSTANCE_ID"
fi

if [[ -z "$(env_get BEDOO_FORKS_URL)" ]]; then
    # https://github.com/<owner>/bedoo(.git) or git@github.com:<owner>/bedoo(.git) -> https://github.com/<owner>
    origin="$(git -C "$ROOT" remote get-url origin 2>/dev/null || true)"
    forks="$(sed -nE 's#^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+)/[^/]+$#https://github.com/\2#p' <<<"$origin")"
    if [[ -n "$forks" ]]; then
        env_set BEDOO_FORKS_URL "$forks"
        say "set BEDOO_FORKS_URL from the git remote origin"
    else
        say "WARNING: BEDOO_FORKS_URL is empty and could not be derived from the git remote origin; set it in .env"
    fi
fi

# --- render run/odoo.conf ------------------------------------------------------
[[ -f "$TEMPLATE" ]] || die "missing $TEMPLATE"
mkdir -p "$ROOT/run"

company="$(env_get BEDOO_COMPANY)"
overlay=""
if [[ -n "$company" ]]; then
    [[ "$company" =~ ^[A-Za-z0-9_.-]+$ ]] || die "BEDOO_COMPANY contains invalid characters"
    overlay="$ROOT/config/company/$company.conf"
    [[ -f "$overlay" ]] || die "BEDOO_COMPANY=$company but $overlay does not exist"
fi

# Python does the parsing: .env values, ${VAR} substitution, validation and the
# configparser merge of the company overlay.
python3 - "$ENV_FILE" "$TEMPLATE" "$overlay" "$OUT" "$quiet" "$ROOT/repos.yaml" <<'PY'
import configparser, io, os, re, sys, uuid

env_file, template, overlay, out, quiet, repos = sys.argv[1:7]

def die(msg):
    sys.exit(f"40-config: ERROR: {msg}")

env = {}
with open(env_file) as f:
    for raw in f:
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
            value = value[1:-1]
        env[key.strip()] = value

role = env.get('BEDOO_ROLE') or 'dev'
peppol = env.get('BEDOO_PEPPOL_MODE') or 'test'
env['BEDOO_ROLE'], env['BEDOO_PEPPOL_MODE'] = role, peppol
if role not in ('dev', 'test', 'prod'):
    die(f"BEDOO_ROLE must be dev, test or prod, not {role!r}")
if peppol not in ('test', 'demo', 'prod'):
    die(f"BEDOO_PEPPOL_MODE must be test, demo or prod, not {peppol!r}")
if peppol == 'prod' and role != 'prod':
    die("BEDOO_PEPPOL_MODE=prod is only allowed with BEDOO_ROLE=prod")
try:
    if uuid.UUID(env.get('BEDOO_INSTANCE_ID', '')).version != 4:
        raise ValueError
except ValueError:
    die("BEDOO_INSTANCE_ID is not a UUID4")
for key in ('BEDOO_DB_PASSWORD', 'BEDOO_ADMIN_PASSWD'):
    if not env.get(key):
        die(f"{key} is empty")
    if any(c in env[key] for c in '\n\r'):
        die(f"{key} contains a newline")

# Settings derived from the role.
derived = {
    'dev':  dict(LIST_DB='True',  DEV_MODE='reload,xml', WORKERS='0', PROXY_MODE='False'),
    'test': dict(LIST_DB='False', DEV_MODE='',           WORKERS='0', PROXY_MODE='True'),
    'prod': dict(LIST_DB='False', DEV_MODE='',           WORKERS='2', PROXY_MODE='True'),
}[role]
for k, v in derived.items():
    env['BEDOO_CONF_' + k] = v

# addons_path: Odoo, every ./oca/<repo> entry of repos.yaml in file order, bedoo's own addons.
with open(repos) as f:
    oca = re.findall(r'^\./oca/([A-Za-z0-9_.-]+):\s*$', f.read(), re.M)
if not oca:
    die(f"no ./oca/<repo> entries found in {repos}")
env['BEDOO_CONF_ADDONS_PATH'] = ','.join(
    ['/opt/bedoo/src/odoo/addons'] + [f'/opt/bedoo/src/oca/{r}' for r in oca] + ['/opt/bedoo/addons'])

with open(template) as f:
    text = f.read()

missing = set()
def subst(m):
    name = m.group(1)
    if name not in env:
        missing.add(name)
        return ''
    return env[name]
# Substitute ${VAR} outside comment lines only.
text = ''.join(
    line if line.lstrip().startswith((';', '#'))
    else re.sub(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}', subst, line)
    for line in text.splitlines(keepends=True))
if missing:
    die("template variables not defined in .env: " + ", ".join(sorted(missing)))

def parser():
    p = configparser.RawConfigParser(interpolation=None, comment_prefixes=(';', '#'))
    p.optionxform = str
    return p

conf = parser()
conf.read_string(text, source=template)

if overlay:
    ov = parser()
    ov.read(overlay)
    for section in ov.sections():
        for key, value in ov.items(section):
            if section == 'bedoo' and key in ('role', 'instance_id'):
                die(f"{overlay}: [bedoo] {key} comes from .env and cannot be overridden")
            if not conf.has_section(section):
                conf.add_section(section)
            conf.set(section, key, value)
    if conf.get('bedoo', 'peppol_mode', fallback='test') == 'prod' and role != 'prod':
        die(f"{overlay}: peppol_mode = prod is only allowed with BEDOO_ROLE=prod")

buf = io.StringIO()
buf.write("; GENERATED by setup/40-config.sh from config/odoo.conf.tmpl"
          + (f" + {os.path.basename(overlay)}" if overlay else "") + ". Do not edit.\n")
conf.write(buf)
new = buf.getvalue()

old = None
if os.path.exists(out):
    with open(out) as f:
        old = f.read()
if new != old:
    # Write in place (no rename): the file is bind-mounted into the container.
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(new)
    if quiet != '1':
        print(f"40-config: rendered {out} (role={role}, peppol_mode={peppol})", file=sys.stderr)
os.chmod(out, 0o600)
PY
