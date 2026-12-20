#!/usr/bin/env bash
# System packages for Odoo 20 on Debian 13 (trixie). Runs inside the image build as root.
#   setup/00-system.sh               runtime packages, locales, wkhtmltopdf (no git, no curl:
#                                    curl only fetches wkhtmltopdf and is purged afterwards)
#   setup/00-system.sh --build-deps  compilers and -dev headers, only for building the venv
#                                    (the image's build stage; the runtime stages never get them)
#   setup/00-system.sh --dev         git (for `bedoo sources`) and headless Chromium for Odoo's
#                                    browser tests (HOOT, tours, clickbot); only the dev stage,
#                                    never prod
# Idempotent: safe to re-run.
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
mode="${1:-runtime}"

WKHTMLTOX_URL="https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-3/wkhtmltox_0.12.6.1-3.bookworm_amd64.deb"
WKHTMLTOX_SHA256="98ba0d157b50d36f23bd0dedf4c0aa28c7b0c50fcdcdc54aa5b6bbba81a3941d"
LOCALES=(en_US.UTF-8 nl_BE.UTF-8 fr_BE.UTF-8)

apt_install() {
    apt-get install -y --no-install-recommends "$@"
}

apt-get update

if [[ "$mode" == "--build-deps" ]]; then
    # Build deps for pinned packages without cp313 wheels (psycopg2, python-ldap).
    apt_install \
        build-essential pkg-config python3-dev python3-venv \
        libpq-dev libldap-dev libsasl2-dev \
        libxml2-dev libxslt1-dev libjpeg-dev zlib1g-dev libffi-dev
    apt-get clean
    rm -rf /var/lib/apt/lists/*
    exit 0
fi
if [[ "$mode" == "--dev" ]]; then
    # git: git-aggregator (`bedoo sources`) runs in the dev image.
    # Debian's headless-only Chromium build (~200 MB smaller than `chromium`). Odoo does not
    # look for this name on PATH, so the dev image sets ODOO_BROWSER_BIN to it.
    apt_install git chromium-headless-shell
    chromium-headless-shell --version
    apt-get clean
    rm -rf /var/lib/apt/lists/*
    exit 0
fi
[[ "$mode" == "runtime" ]] || { echo "usage: $0 [--build-deps|--dev]" >&2; exit 2; }

# Runtime basics, client tools, fonts and locales.
# libpq5, libldap2 and libsasl2-2 are what the compiled psycopg2 and python-ldap
# extensions link against (checked with ldd); all other wheels bundle their libraries.
apt_install \
    ca-certificates gettext-base locales tzdata \
    python3 \
    postgresql-client-17 \
    libpq5 libldap2 libsasl2-2 \
    libmagic1t64 \
    fontconfig \
    fonts-dejavu-core fonts-noto-core fonts-inconsolata fonts-font-awesome \
    fonts-roboto-unhinted fonts-urw-base35

# Locales
for loc in "${LOCALES[@]}"; do
    sed -i "s/^# *\(${loc} UTF-8\)/\1/" /etc/locale.gen
    grep -q "^${loc} UTF-8" /etc/locale.gen || echo "${loc} UTF-8" >> /etc/locale.gen
done
locale-gen
update-locale LANG=en_US.UTF-8

# wkhtmltopdf: prefer the upstream patched-qt build (headers/footers, page breaks).
install_wkhtmltox() {
    local tmp deb
    tmp="$(mktemp -d)"
    deb="${tmp}/wkhtmltox.deb"
    # curl is only needed for this download; it is purged below, so the runtime has none.
    apt_install curl
    curl -fsSL -o "${deb}" "${WKHTMLTOX_URL}" || { rm -rf "${tmp}"; return 1; }
    if ! echo "${WKHTMLTOX_SHA256}  ${deb}" | sha256sum -c --quiet -; then
        echo "ERROR: wkhtmltox .deb checksum mismatch" >&2
        rm -rf "${tmp}"
        exit 1
    fi
    # The bookworm .deb depends on libssl3/libpng16-16; trixie's t64 packages provide them.
    apt_install "${deb}" || { rm -rf "${tmp}"; return 1; }
    rm -rf "${tmp}"
    wkhtmltopdf --version >/dev/null
}

# Process substitution, not a pipe: with pipefail, grep -q may SIGPIPE wkhtmltopdf.
if grep -q 'with patched qt' < <(wkhtmltopdf --version 2>/dev/null); then
    echo "wkhtmltopdf (patched qt) already installed"
elif install_wkhtmltox; then
    echo "Installed upstream wkhtmltox (patched qt)"
else
    echo "WARNING: upstream wkhtmltox 0.12.6.1-3 did not install/run on this system;" >&2
    echo "WARNING: falling back to Debian's wkhtmltopdf (unpatched qt: headers/footers may render poorly)." >&2
    apt-get purge -y wkhtmltox 2>/dev/null || true
    apt_install wkhtmltopdf || {
        echo "ERROR: no wkhtmltopdf package available (Debian 13 dropped it from main)" >&2
        exit 1
    }
fi
wkhtmltopdf --version

# The runtime image ships neither curl nor git (curl was only the wkhtmltopdf download).
apt-get purge -y --auto-remove curl
hash -r  # bash remembers curl's path from the download above
! command -v curl >/dev/null || { echo "ERROR: curl still installed" >&2; exit 1; }
! command -v git >/dev/null || { echo "ERROR: git installed in the runtime image" >&2; exit 1; }

apt-get clean
rm -rf /var/lib/apt/lists/*
