#!/usr/bin/env bash
# System packages for Odoo 20 on Debian 13 (trixie). Runs inside the image build as root.
# Idempotent: safe to re-run.
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

WKHTMLTOX_URL="https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-3/wkhtmltox_0.12.6.1-3.bookworm_amd64.deb"
WKHTMLTOX_SHA256="98ba0d157b50d36f23bd0dedf4c0aa28c7b0c50fcdcdc54aa5b6bbba81a3941d"
LOCALES=(en_US.UTF-8 nl_BE.UTF-8 fr_BE.UTF-8)

apt_install() {
    apt-get install -y --no-install-recommends "$@"
}

apt-get update

# Runtime basics, client tools, fonts and locales.
apt_install \
    ca-certificates curl git gettext-base locales tzdata \
    python3 python3-venv python3-dev \
    postgresql-client-17 \
    libmagic1t64 \
    fontconfig \
    fonts-dejavu-core fonts-noto-core fonts-inconsolata fonts-font-awesome \
    fonts-roboto-unhinted fonts-urw-base35

# Build deps for pinned packages without cp313 wheels (psycopg2, python-ldap).
# The -dev packages are kept: they pull in the runtime libraries the built
# extensions link against, and removing them safely is not worth the complexity.
apt_install \
    build-essential pkg-config \
    libpq-dev libldap-dev libsasl2-dev \
    libxml2-dev libxslt1-dev libjpeg-dev zlib1g-dev libffi-dev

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

apt-get clean
rm -rf /var/lib/apt/lists/*
