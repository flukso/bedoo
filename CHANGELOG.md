# Changelog

All notable changes to bedoo are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow `VERSION`
(`<odoo major>.<minor>.<bedoo major>.<minor>.<patch>`, e.g. `20.0.0.1.0`), which is also the
`bedoo_base` module version. Release tags are `v<VERSION>`.

## [Unreleased]

### Added
- `PLAN.md`: roadmap for Odoo 20 Community with Belgian localisation.
  - Debian 13 containers for dev and prod.
  - The OCA porting order.
  - The Peppol strategy: Odoo's access point, test mode by default, and protection against cloned identities.
  - Bank-agnostic Ponto feed with CODA as the fallback.
  - Peppol XML import as the invoice fallback and for the parallel run.
  - MCP access, read-only by default.
  - The plan for GitHub CI and release workflows.
- `docs/conventions.md`: shared names, paths, image digests, source pins and module interfaces.
- `README.md`: features, architecture, repository structure and quick start.
- Host tooling:
  - `bin/bedoo` CLI: dev pod, sources, config, shell, psql, test, db init, backup and restore, company apply, peppol status and purge-identity, hooks.
  - `container/pod-dev.sh`: rootless podman pod with PostgreSQL 17 and Odoo. Odoo's Peppol prod endpoint is blocked inside the pod.
  - `repos.yaml` and `setup/30-sources.sh`: Odoo 20.0 and the OCA repos (mis-builder, server-ux, reporting-engine, l10n-belgium), shallowly pinned at exact commits.
  - `setup/40-config.sh`: generates `.env` secrets and the per-server instance id, and renders `run/odoo.conf` with the `[bedoo]` section and the company overlay. Refuses `peppol_mode = prod` unless `role = prod`.
  - `setup/host-podman.sh`: one-time check of the dev host's podman setup.
- Container image (`container/Containerfile`, stages `base`, `dev`, `prod`):
  - Base is Debian 13 slim, pinned by digest, with Python 3.13 in `/opt/bedoo/venv`, the PostgreSQL 17 client, and locales en_US, nl_BE and fr_BE.
  - wkhtmltopdf 0.12.6.1 (patched qt), verified by sha256.
  - Non-root user `odoo` (uid 1000).
  - An `odoo` wrapper that passes subcommands (`db`, `shell`, ...) through.
  - `requirements/odoo.txt` is a verbatim copy of Odoo's requirements at the pinned commit; `requirements/bedoo.txt` holds the pinned extras. debugpy and inotify go into the dev stage only.
  - `.containerignore` keeps `.git`, `.env`, `run/`, `backups/`, `config/company/` and the denylist out of every image.
- `bedoo_base` module (20.0.0.1.0): meta-module depending on `l10n_be`, `account`, `purchase`, `account_edi_ubl_cii` and `account_peppol`.
  - **Peppol prod guard:**
    - Odoo's prod fallback in `_get_peppol_edi_mode` is downgraded to the non-prod mode.
    - Hard stops on prod Peppol proxy users, on requests to `peppol.api.odoo.com`, on `PeppolIAPConnector` in prod, and on setting `account_peppol.edi.mode = prod`.
    - The Peppol mode parameter is enforced on every install and update.
  - **Peppol identity binding:** `{database_uuid, database_name, instance_id, edi_mode}` is stored when a connection is created. On any mismatch, requests are refused and the Peppol crons are skipped, with a settings banner.
  - **`bedoo.maintenance`:** `purge_peppol_identity`, `purge_bank_credentials`, `after_nonprod_restore`, `apply_company` (idempotent, validates VAT and KBO numbers) and `peppol_status`.
  - OdooBot (`mail_bot`) is disabled: `bedoo_base` marks it for removal on install and on every update, and Odoo's loader uninstalls it in the same run. Since `mail` is already installed, it isn't auto-installed again.
  - 25 tests. Upstream `account_peppol` tests still pass with the module installed.
- Company-neutral repository:
  - Git-ignored `config/company/` with committed `example.conf` and `example.yaml` templates.
  - Git-ignored `.bedoo-denylist`, enforced by `tools/check-denylist.sh` and the `.githooks/pre-commit` hook.

- GitHub Actions CI (`.github/workflows/ci.yml`), on push to main, pull requests, manual runs and weekly:
  - pre-commit lint.
  - company-neutrality check against the `BEDOO_DENYLIST` repository secret, mandatory on main and on release tags.
  - dev image build, `bedoo_base` tests in a rootless podman pod, and smoke tests: Peppol prod host blocked, company apply with synthetic data, Peppol status match, backup and clone restore with a new `database.uuid`.
  - denylist scan of the dev and prod images, and a prod image build.
- Release workflow (`.github/workflows/release.yml`) on `v<VERSION>` tags:
  - checks the version, the manifest and the CHANGELOG, then runs the full CI.
  - pushes the prod image to GHCR with its digest.
  - generates an SPDX SBOM and a pin list (source shas, base image digests, pip freeze).
  - creates a GitHub release with the CHANGELOG section as notes.
- Dependabot for GitHub Actions versions.
- pre-commit configuration (ruff, ruff-format, xml/yaml/whitespace checks, shellcheck), with ruff settings in `pyproject.toml` and `.shellcheckrc`.

### Fixed
- `setup/00-system.sh`: the wkhtmltopdf check no longer pipes into `grep -q`, which could fail under pipefail.
- `bedoo db init` loads the localized chart of accounts explicitly (`_guess_chart_template` for the company country, so `be_comp` for BE) and refuses to finish with Odoo's generic chart.
  - Odoo 20 defers its automatic chart loading to a hook on the registry object, and that hook was lost when the same run rebuilt the registry to uninstall OdooBot.
  - With `--demo`, demo data is loaded only after the chart (`odoo.modules.loading.force_demo`), because `account`'s demo XML otherwise installs the generic chart first.

### Changed
- GitHub Actions bumped by Dependabot: `actions/checkout` v7, `actions/setup-python` v7, `actions/cache` v6, `actions/upload-artifact` v7.
- The dev pod maps the host user to the image's `odoo` user (`--userns=keep-id:uid=1000,gid=1000`), so hosts and CI runners whose uid is not 1000 work.
- `bedoo_base` Python code is formatted with ruff-format, with no functional change.
- The `bedoo_base` tests use unique company names, so they also pass on a database where a company has already been applied.
- `bedoo db init` creates the database with `odoo db init --country BE` (default; `--country` and `--lang` are options) before installing `bedoo_base`, so the company gets the l10n_be `be_comp` chart instead of Odoo's generic chart. Test and prod roles get a generated admin password.
- The Ponto bank feed is bank-agnostic: it works with any bank Ponto connects to, and no bank is hard-coded.
