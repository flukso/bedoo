#!/usr/bin/env bash
# Once per dev host: check rootless podman prerequisites and make sure the
# storage driver is overlay (with fuse-overlayfs).
#
#   setup/host-podman.sh           check, write storage.conf if absent
#   setup/host-podman.sh --reset   also switch an existing non-overlay store to
#                                  overlay: runs `podman system reset -f`, which
#                                  DELETES ALL images, containers and volumes.
set -euo pipefail

reset=0
case "${1:-}" in
    "") ;;
    --reset) reset=1 ;;
    *) echo "usage: $0 [--reset]" >&2; exit 2 ;;
esac

die() { echo "host-podman: ERROR: $*" >&2; exit 1; }
ok() { echo "host-podman: ok: $*" >&2; }

[[ $EUID -ne 0 ]] || die "run as the developer user, not root (rootless podman)"

command -v podman >/dev/null || die "podman not installed (apt install podman)"
ver="$(podman version --format '{{.Client.Version}}')"
[[ "${ver%%.*}" -ge 4 ]] || die "podman >= 4 required, found $ver"
ok "podman $ver"

user="$(id -un)"
grep -qE "^($user|$(id -u)):" /etc/subuid || die "no /etc/subuid entry for $user (usermod --add-subuids 100000-165535 $user)"
grep -qE "^($user|$(id -u)):" /etc/subgid || die "no /etc/subgid entry for $user (usermod --add-subgids 100000-165535 $user)"
ok "subuid/subgid entries for $user"

fuse="$(command -v fuse-overlayfs || true)"
[[ -n "$fuse" ]] || die "fuse-overlayfs not installed (apt install fuse-overlayfs)"
ok "fuse-overlayfs at $fuse"

command -v git >/dev/null || die "git not installed"

conf="${XDG_CONFIG_HOME:-$HOME/.config}/containers/storage.conf"
if [[ -f "$conf" ]]; then
    ok "$conf exists (left unchanged)"
else
    mkdir -p "$(dirname "$conf")"
    cat > "$conf" <<CONF
[storage]
driver = "overlay"

[storage.options.overlay]
mount_program = "$fuse"
CONF
    ok "wrote $conf"
fi

driver="$(podman info --format '{{.Store.GraphDriverName}}')"
if [[ "$driver" != "overlay" ]]; then
    if (( reset )); then
        echo "host-podman: storage driver is '$driver'; resetting the store (all images, containers, volumes are deleted)" >&2
        podman system reset -f
        driver="$(podman info --format '{{.Store.GraphDriverName}}')"
        [[ "$driver" == "overlay" ]] || die "driver is still '$driver' after reset; check $conf"
    else
        die "storage driver is '$driver', not overlay. Re-run with --reset to switch (deletes the whole podman store)"
    fi
fi
ok "storage driver overlay"
