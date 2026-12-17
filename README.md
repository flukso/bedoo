# bedoo

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

**bedoo** is a reproducible, containerised **Odoo 20 Community** platform for Belgian companies. It starts with invoicing and accounting under Belgian law, and is designed to grow into stock, CRM, quotations, sales orders and project management.

The repository is **company-neutral**. Everything specific to one company (master data, bank accounts, Peppol IDs, credentials) lives in git-ignored files under `config/company/`, so the same code and images serve any company.

> Status: **Phase 1 in progress.** The dev environment, container image, `bedoo_base` and Peppol safety guards are working. GitHub CI and releases are next. See [PLAN.md](PLAN.md) for the full roadmap.

## Features

| Area | Feature | Status |
|---|---|---|
| Platform | Debian 13 (trixie) container image, Python 3.13, PostgreSQL 17, rootless podman | ✅ |
| Platform | Pinned sources: Odoo and OCA repos at exact commits through git-aggregator | ✅ |
| Platform | `bin/bedoo` CLI: dev pod, DB init, tests, backup and restore, company setup | ✅ |
| Platform | Internal versioning and migrations (`bedoo_base` version and `migrations/`) | 🚧 Phase 1 (version ✅, upgrade command 📋) |
| Platform | GitHub CI (lint, company-neutrality check, build, tests, smoke) and tagged releases (GHCR image, SBOM, pins) | 🚧 workflows written, first GitHub run pending |
| Accounting | Belgian localisation `l10n_be` (`be_comp` chart of accounts, taxes, fiscal positions); invoice PDF and Peppol BIS 3 UBL export | ✅ |
| Purchasing | Outgoing purchase orders (`purchase`; no receipts until stock is added), PO to vendor bill | ✅ |
| Platform | OdooBot (`mail_bot`) disabled: uninstalled on every install and update of `bedoo_base` | ✅ |
| Peppol | Odoo access point (`account_peppol`), **test mode by default**. Prod is only possible on the production server | ✅ guards (registration: 📋) |
| Peppol | Clone protection: the Peppol identity is bound to `database.uuid`, the database name and the server instance | ✅ |
| Peppol | Import of Peppol XML exports from the previous provider (fallback and parallel run), with hard deduplication | 📋 Phase 3b |
| Accounting | OCA reports ported to 20.0: Belgian P&L, balance sheet, VAT return with Intervat XML, client listing, GL, trial balance, assets, reconciliation | 📋 Phase 2 |
| Banking | Ponto (PSD2) transaction feed for any Ponto-connected bank, with CODA import as a permanent fallback and cross-source dedup | 📋 Phase 3 |
| Banking | Supplier payments: SEPA pain.001 export and Ponto payment initiation | 📋 Phase 3 |
| AI | External MCP server on the JSON-2 API: read-only by default, write access switchable with an expiry | 📋 Phase 4 |

Legend: ✅ done · 🚧 in progress · 📋 planned

## Architecture

```
                host (any Linux with rootless podman)
┌──────────────────────────────────────────────────────────────────┐
│  bin/bedoo ──► podman pod "bedoo-dev"   (127.0.0.1:8069 / :8072)  │
│               ┌─────────────────────────┬──────────────────────┐ │
│               │ bedoo-dev-odoo          │ bedoo-dev-db         │ │
│               │ localhost/bedoo:dev     │ postgres:17-trixie   │ │
│               │ Debian 13, Python 3.13  │ (pinned by digest)   │ │
│               │ /opt/bedoo/src   ◄── ./src (bind, dev)        │ │
│               │ /opt/bedoo/addons◄── ./addons (bind, dev)     │ │
│               │ /etc/bedoo/odoo.conf ◄── ./run/odoo.conf (ro) │ │
│               │ /var/lib/bedoo  (volume: filestore)           │ │
│               │                         │ volume: pgdata       │ │
│               └─────────────────────────┴──────────────────────┘ │
└──────────────────────────────────────────────────────────────────┘
```

- **One image, two stages.** `dev` bind-mounts the sources for live editing. `prod` bakes the pinned sources and `addons/` in. Production runs the same image under podman with quadlet units on Debian 13 hosts.
- **Configuration.** `config/odoo.conf.tmpl` and `.env` are rendered into `run/odoo.conf`, with the git-ignored `config/company/<name>.conf` merged on top. bedoo's own settings live in a `[bedoo]` section: `role`, `instance_id` and `peppol_mode`.
- **`bedoo_base`** is the meta-module. Its `depends` list defines what is installed, and its version is the bedoo release. It also contains:
  - the **Peppol prod guard**: every instance runs in `test` unless it is configured as `role = prod` and `peppol_mode = prod`.
  - the **Peppol identity binding**: Peppol calls are refused when `database.uuid` or the server's `instance_id` no longer match, which is what happens on a restored clone.
  - the `bedoo.maintenance` helpers for restore purges and company setup.
- **Backups and restores** go through Odoo's own `db dump` and `db load`. A non-prod restore always gets a **new `database.uuid`** and has its Peppol and bank credentials purged.

## Repository structure

```
bin/bedoo                  host CLI (dev pod, sources, config, DB, tests, backup/restore, company apply)
container/
  Containerfile            image: base → dev → prod (debian:trixie-slim, pinned digest)
  pod-dev.sh               podman pod functions used by bin/bedoo
setup/
  00-system.sh             image build: system packages, locales, fonts, wkhtmltopdf, psql 17
  10-python.sh             image build: venv + pinned Python requirements
  30-sources.sh            fetch pinned Odoo/OCA sources (git-aggregator) into src/
  40-config.sh             render run/odoo.conf from template + .env + company overlay
  host-podman.sh           one-time dev-host check: rootless podman with overlay storage
repos.yaml                 pinned source repositories (Odoo + OCA, later the project's own forks)
requirements/              Odoo's requirements (verbatim, pinned commit) + bedoo extras
config/
  odoo.conf.tmpl           Odoo config template
  company/                 git-ignored, except example.conf / example.yaml (placeholders)
addons/
  bedoo_base/              meta-module, guards, maintenance helpers, migrations/
docs/conventions.md        names, paths, pins and interfaces shared by all components
tools/check-denylist.sh    company-neutrality check (local git-ignored .bedoo-denylist)
.githooks/pre-commit       runs the denylist check on staged changes
PLAN.md                    roadmap, decisions, risks
.github/
  workflows/ci.yml         lint, neutrality check, dev image build + tests + smoke, prod image build (push/PR/weekly)
  workflows/release.yml    on tag v<VERSION>: verify, full CI, push prod image to GHCR, SBOM + pins, GitHub release
  actions/denylist/        composite action: company-neutrality check with the BEDOO_DENYLIST secret
  actions/podman-setup/    composite action: rootless podman on the runner
  dependabot.yml           weekly GitHub Actions version bumps
.pre-commit-config.yaml    ruff, ruff-format, xml/yaml/whitespace checks, shellcheck
pyproject.toml             ruff configuration (no Python package)
.shellcheckrc              shellcheck: follow sourced files relative to the script
CHANGELOG.md               notable changes per release (Keep a Changelog)
VERSION                    bedoo release version (= bedoo_base module version)
```

Git-ignored at runtime: `src/` (fetched sources), `run/` (rendered config), `.env`, `backups/`, `config/company/*`, `.bedoo-denylist`.

## Quick start (development)

Requirements on the host: rootless podman (≥ 4) with overlay storage (`setup/host-podman.sh` checks this), git and python3.

```sh
bin/bedoo hooks install          # pre-commit company-neutrality check
bin/bedoo config                 # creates .env (secrets, instance id) and run/odoo.conf
bin/bedoo dev build              # build localhost/bedoo:dev
bin/bedoo sources                # fetch pinned Odoo + OCA sources into src/
bin/bedoo dev up                 # start PostgreSQL + Odoo → http://127.0.0.1:8069
bin/bedoo db init bedoo_dev --demo  # dev login admin / admin; --country defaults to BE (be_comp chart, demo data loaded after it)
bin/bedoo db init bedoo_test
bin/bedoo test bedoo_base bedoo_test
```

Lint locally with `pre-commit run --all-files`. CI needs the repository secret `BEDOO_DENYLIST` (one term per line). Without it, the neutrality check only warns on pull requests and fails on `main` and on release tags.

Company setup: copy `config/company/example.{conf,yaml}` to `config/company/<name>.{conf,yaml}` (git-ignored), fill them in, set `BEDOO_COMPANY=<name>` in `.env`, then run `bin/bedoo config` and `bin/bedoo company apply <name> <db>`.

## Safety rules

- **Peppol:** `test` is the default everywhere, and Odoo's Peppol prod endpoint is blocked inside dev containers. Only the production server (`role = prod`, `peppol_mode = prod`) may register in prod, which is the planned migration from the current provider.
- **Clones:** never restore with a plain `pg_restore`. Use `bin/bedoo restore`, which gives non-prod copies a new identity and purges their credentials.
- **Company neutrality:** no company-specific data in commits or images. The pre-commit hook and CI enforce this.

## License

Own modules are licensed under LGPL-3 unless stated otherwise. Odoo Community is LGPL-3. OCA modules carry their own licences (mostly AGPL-3).
