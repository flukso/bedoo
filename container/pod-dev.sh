# shellcheck shell=bash
# Dev pod functions, sourced by bin/bedoo. Expects BEDOO_ROOT and the .env
# variables (BEDOO_DB_PASSWORD, BEDOO_HTTP_PORT, BEDOO_LP_PORT) to be set.
#
# Layout (docs/conventions.md "Dev pod"):
#   pod bedoo-dev           userns keep-id, ports on 127.0.0.1, --add-host for Peppol prod
#   bedoo-dev-db            postgres, volume bedoo-dev-pgdata
#   bedoo-dev-odoo          odoo server, volume bedoo-dev-data, bind mounts of the tree
#
# Notes:
# - keep-id:uid=1000,gid=1000 maps the host user (whatever its uid, e.g. 1001
#   on CI runners) to the image's `odoo` user, so bind mounts (src/, backups/)
#   stay writable and the image volumes (owned by 1000) too.
# - --add-host and --userns are set on the pod: podman refuses them on a
#   container that joins a pod (it shares the pod's /etc/hosts and namespaces).
# - Odoo is started through odoo-bin with the subcommand first, because
#   `odoo-bin -c x db ...` would treat `db` as a server argument.
# - One-off commands: `podman exec` into bedoo-dev-odoo when it runs, else a
#   `podman run --rm` of the same image in the pod. Running `odoo -i` next to
#   the server on the same DB is fine for dev.

BEDOO_IMAGE_DEV="localhost/bedoo:dev"
BEDOO_PG_IMAGE="docker.io/library/postgres:17-trixie@sha256:2c8b5bd9fc09bfde001dd6a6f7cd19294a20be098d555b64c945a1de8a233a49"
BEDOO_POD="bedoo-dev"
BEDOO_DB_CT="bedoo-dev-db"
BEDOO_ODOO_CT="bedoo-dev-odoo"
BEDOO_PGDATA_VOL="bedoo-dev-pgdata"
BEDOO_DATA_VOL="bedoo-dev-data"
BEDOO_ODOO_BIN="/opt/bedoo/src/odoo/odoo-bin"
BEDOO_ODOO_CONF="/etc/bedoo/odoo.conf"
BEDOO_PEPPOL_PROD_HOST="peppol.api.odoo.com"

ct_running() { [[ "$(podman container inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" == "true" ]]; }
ct_exists() { podman container exists "$1"; }

pod_create() {
    podman pod exists "$BEDOO_POD" && return 0
    echo "Creating pod $BEDOO_POD" >&2
    podman pod create --name "$BEDOO_POD" \
        --userns=keep-id:uid=1000,gid=1000 \
        --add-host "$BEDOO_PEPPOL_PROD_HOST:0.0.0.0" \
        -p "127.0.0.1:${BEDOO_HTTP_PORT:-8069}:8069" \
        -p "127.0.0.1:${BEDOO_LP_PORT:-8072}:8072" \
        -p "127.0.0.1:5678:5678" >/dev/null
}

db_start() {
    pod_create
    if ! ct_exists "$BEDOO_DB_CT"; then
        echo "Creating container $BEDOO_DB_CT" >&2
        # keep-id makes the image user the default; postgres must start as root
        # so its entrypoint can chown the data dir and drop to the postgres user.
        podman create --name "$BEDOO_DB_CT" --pod "$BEDOO_POD" --user 0:0 \
            -v "$BEDOO_PGDATA_VOL:/var/lib/postgresql/data" \
            -e POSTGRES_USER=odoo \
            -e POSTGRES_PASSWORD="$BEDOO_DB_PASSWORD" \
            -e POSTGRES_DB=postgres \
            "$BEDOO_PG_IMAGE" >/dev/null
    fi
    ct_running "$BEDOO_DB_CT" || podman start "$BEDOO_DB_CT" >/dev/null
    db_wait
}

db_wait() {
    local _
    for _ in $(seq 1 60); do
        # -h localhost: wait for TCP, the entrypoint's init phase only listens on the socket.
        if podman exec "$BEDOO_DB_CT" pg_isready -q -h localhost -U odoo -d postgres 2>/dev/null; then
            return 0
        fi
        ct_running "$BEDOO_DB_CT" || { podman logs --tail 30 "$BEDOO_DB_CT" >&2; die "$BEDOO_DB_CT stopped"; }
        sleep 1
    done
    die "PostgreSQL in $BEDOO_DB_CT not ready after 60s"
}

# Options shared by the server container and one-off containers.
odoo_ct_opts() {
    [[ -f "$BEDOO_ROOT/run/odoo.conf" ]] || die "run/odoo.conf missing; run 'bedoo config'"
    [[ -f "$BEDOO_ROOT/src/odoo/odoo-bin" ]] || die "src/odoo missing; run 'bedoo sources'"
    mkdir -p "$BEDOO_ROOT/backups"
    printf '%s\n' \
        --pod "$BEDOO_POD" \
        -v "$BEDOO_DATA_VOL:/var/lib/bedoo" \
        -v "$BEDOO_ROOT/src:/opt/bedoo/src" \
        -v "$BEDOO_ROOT/addons:/opt/bedoo/addons" \
        -v "$BEDOO_ROOT/repos.yaml:/opt/bedoo/repos.yaml:ro" \
        -v "$BEDOO_ROOT/run/odoo.conf:$BEDOO_ODOO_CONF:ro" \
        -v "$BEDOO_ROOT/backups:/opt/bedoo/backups"
}

image_check() {
    podman image exists "$BEDOO_IMAGE_DEV" || die "image $BEDOO_IMAGE_DEV not found; run 'bedoo dev build'"
}

# Hash of everything the image is built from; stored as the label bedoo.inputs
# by `bedoo dev build` and compared by `bedoo upgrade`.
image_inputs_hash() {
    (
        cd "$BEDOO_ROOT"
        cat container/Containerfile setup/00-system.sh setup/10-python.sh requirements/*.txt
    ) | sha256sum | cut -c1-16
}

image_fresh_check() {
    local have want
    image_check
    have="$(podman image inspect -f '{{index .Config.Labels "bedoo.inputs"}}' "$BEDOO_IMAGE_DEV" 2>/dev/null || true)"
    want="$(image_inputs_hash)"
    [[ "$have" == "$want" ]] || die "image $BEDOO_IMAGE_DEV is older than container/, setup/ or requirements/; run 'bedoo dev build'"
}

# Every src/<dir> must be at the sha pinned in repos.yaml.
sources_check() {
    local dir sha head n=0
    while read -r dir sha; do
        n=$((n + 1))
        head="$(git -C "$BEDOO_ROOT/src/$dir" rev-parse HEAD 2>/dev/null || true)"
        [[ "$head" == "$sha" ]] || die "src/$dir is at ${head:-nothing}, repos.yaml pins $sha; run 'bedoo sources'"
    done < <(awk '
        /^\.\/[^ ]+:[[:space:]]*$/ { dir = substr($1, 3, length($1) - 3) }
        /^[[:space:]]*- origin [0-9a-f]{40}[[:space:]]*$/ { print dir, $3 }
    ' "$BEDOO_ROOT/repos.yaml")
    (( n > 0 )) || die "no pins found in repos.yaml"
}

odoo_start() {
    image_check
    db_start
    if ! ct_exists "$BEDOO_ODOO_CT"; then
        local opts
        mapfile -t opts < <(odoo_ct_opts)
        echo "Creating container $BEDOO_ODOO_CT" >&2
        podman create --name "$BEDOO_ODOO_CT" "${opts[@]}" \
            "$BEDOO_IMAGE_DEV" python "$BEDOO_ODOO_BIN" -c "$BEDOO_ODOO_CONF" >/dev/null
    fi
    ct_running "$BEDOO_ODOO_CT" || podman start "$BEDOO_ODOO_CT" >/dev/null
}

pod_up() {
    odoo_start
    echo "bedoo dev is up: http://127.0.0.1:${BEDOO_HTTP_PORT:-8069}/web/login" >&2
}

# Stop and remove the containers and the pod; named volumes are kept.
pod_down() {
    if podman pod exists "$BEDOO_POD"; then
        podman pod stop -t 20 "$BEDOO_POD" >/dev/null
        podman pod rm -f "$BEDOO_POD" >/dev/null
        echo "Pod $BEDOO_POD removed (volumes $BEDOO_PGDATA_VOL, $BEDOO_DATA_VOL kept)" >&2
    else
        echo "Pod $BEDOO_POD does not exist" >&2
    fi
}

pod_ps() {
    podman pod ps --filter "name=^${BEDOO_POD}\$"
    podman ps -a --pod --filter "pod=$BEDOO_POD"
}

pod_logs() {
    ct_exists "$BEDOO_ODOO_CT" || die "$BEDOO_ODOO_CT does not exist"
    podman logs "$@" "$BEDOO_ODOO_CT"
}

# Run a command in the odoo environment: exec into the server container when
# it runs, otherwise a throw-away container in the pod. stdin is passed on;
# a tty is allocated only when stdin and stdout are terminals.
odoo_exec() {
    image_check
    db_start
    local tty=()
    [[ -t 0 && -t 1 ]] && tty=(-t)
    if ct_running "$BEDOO_ODOO_CT"; then
        podman exec -i "${tty[@]}" "$BEDOO_ODOO_CT" "$@"
    else
        local opts
        mapfile -t opts < <(odoo_ct_opts)
        podman run --rm -i "${tty[@]}" "${opts[@]}" "$BEDOO_IMAGE_DEV" "$@"
    fi
}

# odoo_bin [subcommand] [args...]: odoo-bin with the config file, subcommand first.
odoo_bin() {
    if [[ $# -gt 0 && "$1" != -* ]]; then
        local sub="$1"; shift
        odoo_exec python "$BEDOO_ODOO_BIN" "$sub" -c "$BEDOO_ODOO_CONF" "$@"
    else
        odoo_exec python "$BEDOO_ODOO_BIN" -c "$BEDOO_ODOO_CONF" "$@"
    fi
}

# Run python code from stdin in `odoo shell -d <db>`.
odoo_shell_stdin() {
    local db="$1"
    odoo_bin shell -d "$db" --no-http --log-level=warn
}

db_psql() {
    db_start
    local tty=()
    [[ -t 0 && -t 1 ]] && tty=(-t)
    podman exec -i "${tty[@]}" -e PGPASSWORD="$BEDOO_DB_PASSWORD" "$BEDOO_DB_CT" \
        psql -h localhost -U odoo "$@"
}
