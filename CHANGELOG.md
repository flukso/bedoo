# Changelog

All notable changes to bedoo are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow `VERSION`
(`<odoo major>.<minor>.<bedoo major>.<minor>.<patch>`, e.g. `20.0.0.1.0`), which is also the
`bedoo_base` module version. Release tags are `v<VERSION>`.

## [Unreleased]

## [20.0.0.4.4] - 2026-12-21

### Fixed
- MCP `create_record` and `update_record` (20.0.0.4.3) wrote inside a savepoint whose close flushed through the request's default environment, which has no user: an updated record lost its `write_uid` instead of being attributed to `mcp_rw`. The tools now flush as their own user before the savepoint closes. 20.0.0.4.3 failed this test in CI and was never published; this release contains all of its changes.

## [20.0.0.4.3] - 2026-12-21

### Fixed
- XML import created Swiss suppliers without their VAT number when the document gives it as a bare UID (`CHE115356067`, as Billtobox does): Odoo's Swiss check requires the `MWST`/`TVA`/`IVA` suffix and dropped the number. The supplier's VAT number from a UBL document now gets the `MWST` suffix when it is a bare Swiss UID.
- MCP `create_record` and `update_record` could set fields Odoo derives itself, which do not last: `res.partner.is_company`, computed from the VAT number, was recomputed to `false` right after `create_record` reported success with `true`, and a value set by `update_record` lasted only until the next recomputation (e.g. a VAT change). Both tools now refuse computed read-only fields up front, naming them, and for editable computed fields compare what Odoo kept with what they were given and refuse the call (nothing saved) when it differs.
- XML import refused documents whose supplier carries no VAT number, Peppol endpoint or registration at all ("Cannot identify the document: missing supplier VAT number or endpoint"), such as toll, restaurant and non-EU receipts in Billtobox exports. The deduplication key now falls back to the supplier's name, `NAME:<name>` (upper-cased, without accents and punctuation, e.g. `NAME:VINCIAUTOROUTES`), only when no real identifier exists. The country is left out of the key: such exports often carry a default country (Billtobox puts BE), which a later correction would change. A supplier whose name is spelled differently in another document gets another key, so such a duplicate is not caught.

## [20.0.0.4.2] - 2026-12-21

### Fixed
- XML import refused invoices whose parties carry legacy e-FFF identifier schemes (`schemeID="BE:VAT"`, `"BE:CBE"`, `"DE:VAT"`, ...), as exported by Billtobox, with "Not for this company": the scheme was kept as a prefix (`BE:VAT:BE0123456749`), so the company's own VAT number never matched. `XX:VAT` identifiers now normalise to the plain VAT number (the country prefix is added when missing) and `BE:CBE` to the Belgian VAT form, like `0208`; other legacy schemes (`FR:SIREN`, `NL:KVK`, ...) stay qualified.

## [20.0.0.4.1] - 2026-12-20

### Changed
- The prod image ships only the Dutch, French and German translations of Odoo and the OCA modules (English is the source language): a new build stage `prod-src` runs `setup/35-prune-translations.sh` on the pinned sources before they are copied into the image. The sources in the image drop from 1.2 GB to 0.4 GB, and the image from 2.0 GB to 1.2 GB (unpacked). The languages are set by the build argument `BEDOO_LANGS` (default `nl fr de`); another language can still be activated in Odoo but stays untranslated. The dev image keeps all translations.

### Fixed
- `bedoo dev build` set the image's input hash with `podman build --label`, which does not invalidate the layer cache. After a change that leaves the dev stage untouched (e.g. one to the prod stage only), the cached dev image kept its old hash and `bedoo upgrade` refused it as stale. The hash is now the build argument `BEDOO_INPUTS` of a `LABEL` step at the end of the dev stage, so a new hash rebuilds that step only.

## [20.0.0.4.0] - 2026-12-20

First tagged release. The earlier version numbers mentioned below (20.0.0.1.0 to 20.0.0.3.0) were internal milestones, not releases.

### Added
- **Phase 4: MCP inside Odoo**, module `bedoo_mcp` (20.0.1.0.0; not a dependency of `bedoo_base` yet, so not installed by `db init` or `upgrade`):
  - every tool call of a read-only key or OAuth connection runs on its own read-only PostgreSQL transaction, and the request's cursor is read-only while the tool runs: no tool can write through it, whether it declares nothing, claims to read, uses `sudo()`, raw SQL or the request's environment. Read-only credentials also get a read-only AI scope, which hides write tools. The call log is still written, for refused and failed calls too;
  - MCP keys and OAuth connections may only belong to two internal users without a password: `mcp_ro` (accounting read-only, which also reads purchase orders) and `mcp_rw` (invoicing and purchase user, archived by default). Keys are read-only (`ro`) by default; an `rw` key belongs to `mcp_rw` and expires within 30 days (7 by default). An OAuth connection acts as `mcp_ro`, read-only, for the person who approved it, who must hold every group of `mcp_ro` and can still see and end it;
  - write tools `create_record` and `update_record`, only for the models of the `bedoo_mcp.write_models` allowlist, each call waiting for the person's approval; writes are attributed to `mcp_rw`;
  - servers "bedoo (read-only)" (read tools, read-only scope, OAuth off, no key created) and "bedoo (read/write)" (archived until write access is enabled);
  - `bedoo mcp status|enable-write|disable-write <db>`: `enable-write [--days N] [--models a,b]` unarchives `mcp_rw`, sets the allowlist, puts the write tools (with approval) on the write server and prints a new `rw` key once; `disable-write` archives `mcp_rw`, expires its keys, ends its connections, takes the write tools off and clears the allowlist, effective for the next request;
  - `after_nonprod_restore` (so `bedoo restore` of a copy) deletes every MCP key, OAuth client, code, connection and pending approval, gives the servers new URLs and closes write access;
  - tests through the real `/mcp` route, among them the write attempts a read-only key must not get through; `config/test-modules.txt` runs `bedoo_mcp`, `ai_tool`, `ai_tool_read` and `ai_oca_mcp`, and excludes the upstream `ai_oca_mcp` tests that create keys for other users, which `bedoo_mcp` refuses by design.
- OCA `ai_tool_read` (generic read tools `list_models`, `get_fields`, `search_read`, with a per-field "AI Read Forbidden" flag) ported to Odoo 20 in our fork of OCA/ai from OCA 18.0, with the search hardening of OCA/ai#174 (no domain or order on a hidden field); the tools declare that they only read.
- OCA `ai_tool` and `ai_oca_mcp` (current 19.0, with OAuth 2.1, AI scopes, rate limit, network allowlist and hashed keys) ported to Odoo 20 in our fork of OCA/ai and pinned in `repos.yaml`, with two fixes: a failed tool's pending writes were committed, and a non-object request body was accepted. Installed together with `bedoo_mcp`, which is not yet a dependency of `bedoo_base`.
- **Phase 3c: backend UI** (bedoo 20.0.0.4.0), installed through `bedoo_base`:
  - OCA `web_responsive` from our fork of OCA/web (`20.0-bedoo` = OCA 20.0 + two 19.0 SCSS fixes for the app menu in standalone/PWA mode): full-screen app menu with menu search, sticky list headers and footers, mobile layout. User preference defaults stay upstream's (canonical search, "milk" theme, no redirect to the app menu).
  - OCA `web_environment_ribbon`, driven by the server's `[bedoo] role` at every page load: green "DEV (db)" on dev, orange "TEST (db)" on test, no ribbon on prod. The module's `ribbon.*` parameters are ignored; the database name is HTML-escaped.
  - `bedoo upgrade` installs both on existing databases (no migration script needed).
  - Tests: the ribbon per role, both modules installed, and a smoke tour (app menu search → invoice list with sticky header → posted invoice with status bar and chatter → purchase order; ribbon shown) at desktop and phone size.
- The dev image (not prod) has headless Chromium (`chromium-headless-shell`) and `websocket-client`, so Odoo's browser tests run locally and in CI: our smoke tours and the 9 `account_financial_report` tours, which were skipped before.
- `config/test-modules.txt` can exclude a single upstream test (`-/<module>:<Class>.<method>`, with the reason next to it); `bedoo test` applies the exclusions to every run. First use: `web_environment_ribbon`'s test of the `ribbon.*` parameters, which bedoo deliberately ignores.
- **Phase 3 and 3b** (bedoo 20.0.0.3.0), four own modules installed through `bedoo_base`:
  - `bedoo_sepa_be_structured`: the Belgian structured communication goes into SEPA credit transfers (pain.001.001.03/.09) as a structured creditor reference (SCOR, issuer BBA, 12 digits) when the creditor's IBAN is Belgian; a wrong check digit or a foreign creditor stays free text; a "Belgian structured (BBA)" communication type, validated when entered by hand.
  - `bedoo_bank_dedup`: Ponto and CODA feed the same journal without double booking. A per-journal primary feed with a covered-until date, a cross-source matcher (amount, date ±2 days, counterparty account, communication, end-to-end id; configurable per journal), a "Possible duplicates" review queue, aliases so re-imports stay idempotent, and the CODA closing balance checked against the books. A CODA import no longer unlinks a Ponto journal from its provider.
  - `bedoo_ponto_payment`: pay a payment order as one Ponto SEPA bulk payment, signed at the bank (PSD2 redirect), with a return route, a status cron and manual refresh/cancel. The pain.001 file stays available, with guards against paying twice; refuses to send when the Ponto provider was purged.
  - `bedoo_invoice_xml_import`: bulk import of Peppol BIS 3 (UBL) XML files or zips with an import report. Sales keep their original number in a "Sales – imported" journal; purchases become draft vendor bills. A unique per-company document key (direction, supplier, number, date, type) refuses duplicates on every UBL import path, including Peppol reception. Optional polling of a server folder inside `[bedoo] xml_import_root`.
- `PLAN.md` Phase 4: MCP now runs inside Odoo (port of OCA `ai_oca_mcp` plus a `bedoo_mcp` hardening module) instead of a separate container. Read-only access stays a hard guarantee through a read-only database transaction.
- **Phase 2: the OCA accounting stack on Odoo 20**, installed through `bedoo_base` (version 20.0.0.2.0). It comes from our forks (`20.0-bedoo`): upstream 20.0 migration PRs merged, plus our own ports and fixes.
  - Reconciliation UI: `account_reconcile_oca`.
  - Bank feeds: Ponto (`account_statement_import_online_ponto`) and CODA (`account_statement_import_coda`, our port).
  - Reports: `account_financial_report` (general ledger, trial balance, aged balance, open items, VAT report).
  - Assets: `account_asset_management`.
  - Supplier payments: payment orders with SEPA credit transfer (pain.001).
  - Belgian VAT: the VAT return (`mis_builder`, `l10n_be_mis_reports`) with Intervat XML (`l10n_be_mis_reports_xml`, our port), and the client and intra-EU listings (`l10n_be_vat_reports`, our port).
- Accounting administrators get "Show Full Accounting Features", which the OCA menus require on Community.
- `bedoo test` takes a comma-separated module list, or `all` for `config/test-modules.txt`. CI runs `all`.
- Regression tests for the checks done by hand, in `bedoo_base` (tagged `bedoo`, each on its own Belgian company with the `be_comp` chart):
  - invoicing: the database chart, BE VAT grids, the invoice PDF, Peppol BIS 3 UBL export, purchase order to vendor bill;
  - bank: auto and manual reconciliation, CODA import and re-import refusal, Ponto setup and pull against a stubbed API (no network), deduplication;
  - payments: SEPA credit transfer in pain.001.001.03 and .09, validated against the XSDs, bill paid;
  - reports and assets: trial balance and aged balance figures, every report in HTML, PDF and xlsx, menu and access rights, depreciation, reversal and sale value;
  - Belgian VAT: exact VAT return grids, the Intervat VAT XML (normal, refund request, nil quarter), the client and intra-EU listings.
- The official Intervat XSDs (v0_9 VAT return, client listing and intra-EU listing, with their common types), vendored verbatim with their sources and sha256 in `tests/data/intervat/SOURCES.md`. Every generated Intervat file is validated against them.
- `tests/cli/test_upgrade.sh`, run in CI: a release bump with a migration script, the no-op second run, the downgrade, stale-image and off-pin refusals, and the unpinned-package check of `setup/10-python.sh`.
- Phase 2 groundwork: forks of 7 OCA repos (account-reconcile, bank-statement-import, account-financial-reporting, account-financial-tools, bank-payment, l10n-belgium, reporting-engine) under bedoo's GitHub owner.
  - Each fork has an integration branch `20.0-bedoo`, pinned in `repos.yaml` as `${BEDOO_FORKS_URL}/<repo>.git`.
  - `bedoo config` derives `BEDOO_FORKS_URL` from the git remote `origin`, and `gitaggregate` runs with `--expand-env`. The owner never appears in the repo.
- `addons_path` is generated from `repos.yaml`.
- `BEDOO_TEST_HTTP_PORT` lets several test runs share the dev pod.
- Python pins `pycoda` 1.1.0 (CODA import) and `Unidecode` 1.4.0 (SEPA).
- `bedoo upgrade <db>... [--dry-run] [--no-backup]`: upgrade databases after a `git pull`.
  - It refuses to run with an image older than its build inputs (image label `bedoo.inputs`), with `src/` off the `repos.yaml` pins, or when a database has a newer `bedoo_base` than the checkout.
  - It stops the server, backs up each database, and updates only the addons whose source changed (`click-odoo-update`, which also runs the module `migrations/`). It then checks that `bedoo_base` is at `VERSION`.
  - `bedoo db init` stores the addon hash baseline.
- `requirements/constraints.txt`: the full pin list of the Python environment, transitive dependencies included, regenerated by `bedoo lock`. Every install uses it, and the build fails if a package is installed but not pinned.
- `markdown2` 2.5.6 (optional Odoo dependency): `mail` renders markdown attachments, and the startup warning is gone.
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
- Container image (`container/Containerfile`, stages `system`, `build`, `build-dev`, `dev`, `prod`):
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

### Changed
- The runtime and prod images no longer contain `git` or `curl`. curl is installed only to download wkhtmltopdf and is purged in the same layer; `setup/00-system.sh` fails if either is left. `git` is installed only in the dev stage, by `setup/00-system.sh --dev` (which replaces `--browser` and also installs the test browser), because `bedoo sources` runs git-aggregator there.
- The image has a separate build stage: compilers and `-dev` headers are installed only there, and the `dev` and `prod` images copy the finished environment. Runtime libraries are `libpq5`, `libldap2` and `libsasl2-2`, checked with `ldd`.
- The image sets `PYTHONPATH=/opt/bedoo/src/odoo`, so click-odoo tools can import Odoo.
- GitHub Actions bumped by Dependabot: `actions/checkout` v7, `actions/setup-python` v7, `actions/cache` v6, `actions/upload-artifact` v7.
- The dev pod maps the host user to the image's `odoo` user (`--userns=keep-id:uid=1000,gid=1000`), so hosts and CI runners whose uid is not 1000 work.
- `bedoo_base` Python code is formatted with ruff-format, with no functional change.
- The `bedoo_base` tests use unique company names, so they also pass on a database where a company has already been applied.
- `bedoo db init` creates the database with `odoo db init --country BE` (default; `--country` and `--lang` are options) before installing `bedoo_base`, so the company gets the l10n_be `be_comp` chart instead of Odoo's generic chart. Test and prod roles get a generated admin password.
- The Ponto bank feed is bank-agnostic: it works with any bank Ponto connects to, and no bank is hard-coded.

### Fixed
- App menu (`web_responsive`): a click on an app icon navigated twice (the link and its handler). Leaving a changed form that cannot be saved (e.g. a new journal from the Invoicing dashboard's "New") then switched the navbar to the other app while the form stayed. OCA's 18.0 fix (#3654) is carried over in our OCA/web fork; a tour checks it.
- Customer invoices without a payment mode lost the company IBAN (none on the PDF, no `PayeeFinancialAccount` in the Peppol UBL): OCA `account_payment_mode` clears the bank account unless "Keep Bank Account Without Payment Mode" is set. `bedoo_base` now turns it on for every company (default for new companies, on install, and in the 20.0.0.3.0 migration). This also accounted for the failures of Odoo's own `account_edi_ubl_cii` tests on the bedoo stack.
- `bedoo restore` of a dump older than the checkout failed half-way: the newer `bedoo_base` could not load, so the Peppol and bank purge never ran and the server stayed stopped. The restore now upgrades an older dump to `VERSION` first, refuses a newer one, and drops the restored database whenever a step fails (fail closed), also when `odoo db load` itself fails; it restarts the server it stopped. `tests/cli/test_upgrade.sh` covers both cases.
- `l10n_be_mis_reports`: the VAT return evaluated every grid to 0. It still looked up the signed tax tags (`+03`, `-03`) that Odoo has not created since 18.0.
- The demo data of `account_peppol` no longer fails on every update of a demo database. `bedoo_base` now owns its `account_peppol.edi.mode` parameter under the demo record's xml id. After demo data loads, `bedoo db init --demo` restores the `test` mode.
- `bedoo test` runs with auto-reload off (`--dev=`), so edits elsewhere no longer restart a test run.
- `setup/00-system.sh`: the wkhtmltopdf check no longer pipes into `grep -q`, which could fail under pipefail.
- `bedoo db init` loads the localized chart of accounts explicitly (`_guess_chart_template` for the company country, so `be_comp` for BE) and refuses to finish with Odoo's generic chart.
  - Odoo 20 defers its automatic chart loading to a hook on the registry object, and that hook was lost when the same run rebuilt the registry to uninstall OdooBot.
  - With `--demo`, demo data is loaded only after the chart (`odoo.modules.loading.force_demo`), because `account`'s demo XML otherwise installs the generic chart first.
