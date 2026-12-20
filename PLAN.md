# bedoo: plan for Odoo 20 Community with Belgian localisation

Status: v0.3, 2026-12-20 (v0.2: Debian 13 containers for dev and prod; v0.3: first release 20.0.0.4.0, Phases 1–3c done, Phase 4 built)
Scope: invoicing and accounting first. Stock, CRM/leads, quotations, sales orders and projects come later.

---

## 0. Facts checked on 2026-12-17 that shape this plan

| Topic | Finding | Consequence |
|---|---|---|
| Odoo 20 runtime | `odoo/release.py` on 20.0: Python **3.12–3.14**, PostgreSQL **≥ 16** | This box runs Debian **12.15**, with Python 3.11 and PostgreSQL 15. Neither meets the minimum. **Decision: dev and production both run in Debian 13 (trixie) containers** (Python 3.13, PG 17). The host only needs podman. |
| Container runtime on this host | Rootless podman 4.3.1, storage driver **vfs**, cgroups v2, no podman-compose, no quadlet (needs ≥ 4.4) | Use `podman pod` driven by `bin/bedoo`, with no compose dependency. Switch the storage driver to `fuse-overlayfs`, because vfs copies every layer in full and is slow and disk-hungry. |
| `l10n_be` | In Community 20.0 | Install as is. |
| Peppol | `account_peppol` (Odoo's certified access point and SMP, through IAP) and `account_edi_ubl_cii` are in Community 20.0. `account_peppol` **auto-installs** with `account_edi_ubl_cii` for BE companies. Modes are `prod` (`peppol.api.odoo.com`), `test` (`peppol.test.odoo.com`, Peppol test network) and `demo` (mocked). **If nothing is configured, `_get_peppol_edi_mode()` falls back to `prod`.** | **Decision: move to Odoo's access point and SMP over time.** Every instance runs in **test** unless it is explicitly the production server. Only the final production server switches to `prod`, and that switch is the Peppol migration away from the current provider (Phase 3b). `bedoo_base` enforces this with a guard. |
| Purchase | `purchase` (depends only on `account`) and `purchase_edi_ubl_bis3` are in Community 20.0 | Scope at the start is **outgoing purchase orders only**: create, confirm and send POs to suppliers, then match vendor bills to them. No `purchase_stock` (no receipts) until stock-keeping is added. No porting needed. |
| CODA, reconciliation widget, assets, financial reports | **Not** in Community: `l10n_be_coda`, `account_reports`, `account_asset` and `account_accountant` are Enterprise-only | Use the OCA equivalents. |
| MCP | Community 20.0 has **no** MCP or `ai` addon. The MCP features in the Odoo 20 marketing are Enterprise-only (the `ai` app, which uses IAP credits). | **Decision:** MCP inside Odoo: port OCA `ai_oca_mcp` (19.0) to our fork, with `bedoo_mcp` for read-only hardening (Phase 4). |
| OCA `l10n-belgium` 20.0 branch | Contains only `companyweb_*` and `l10n_be_mis_reports`. Open PRs: `l10n_be_mis_reports` to 20.0. On 19.0: `account_statement_import_coda`, `l10n_be_mis_reports_xml`, `l10n_be_partner_identification`, `l10n_be_intrastat_product`. | Build on the open PRs and finish the port to 20.0. |

### OCA module availability (18.0 → 20.0)

| Need | OCA module (repo) | On 18.0 | On 20.0 |
|---|---|---|---|
| Belgian P&L, balance sheet, VAT return (MIS) | `l10n_be_mis_reports` (l10n-belgium) | ✅ | ✅ (PR open for fixes) |
| VAT return XML export (Intervat) | `l10n_be_mis_reports_xml` (l10n-belgium) | ✅ | ❌, 19.0 PR open |
| Annual client listing and intra-EU listing | `l10n_be_vat_reports` (l10n-belgium) | ✅ | ❌ |
| KBO/BCE number | `l10n_be_partner_identification` (l10n-belgium) | ✅ | ❌, 19.0 PR open |
| CODA import | `account_statement_import_coda` (l10n-belgium) | ✅ | ❌, 19.0 PR open |
| File import framework | `account_statement_import_file` (bank-statement-import) | ✅ | ✅ |
| Ponto (PSD2) bank feed | `account_statement_import_online_ponto` (bank-statement-import) | ✅ | ❌ (base `_online` is ✅) |
| Bank reconciliation UI | `account_reconcile_oca`, `account_reconcile_model_oca` (account-reconcile) | ✅ | ❌ (only `account_statement_base`) |
| Depreciation / assets | `account_asset_management` (account-financial-tools) | ✅ | ❌ |
| GL, trial balance, aged balances | `account_financial_report` (account-financial-reporting) | ✅ | ❌ |
| SEPA payment files (pain.001) | `account_payment_order`, `account_banking_sepa_credit_transfer` (bank-payment) | ✅ | ❌ (branch empty) |
| MIS engine and dependencies | `mis_builder`, `date_range`, `report_xlsx` | ✅ | ✅ |
| MCP | `ai_oca_mcp` (ai) | – | 19.0 only; ported in our fork |
| Responsive backend UI | `web_responsive` (web) | ✅ | ✅ (merged 2026-10) |

**Bottom line:** the porting work is not only in `l10n-belgium`. The modules that matter most for daily work are the reconciliation widget, assets, payment orders and financial reports, and they live in other OCA repos. They are a prerequisite for everything else.

---

## 1. Architecture of the `bedoo` repository

The tree below is the layout as first planned. The current layout is in [README › Repository structure](README.md#repository-structure) and [docs/conventions.md](docs/conventions.md).

```
bedoo/
├── VERSION                     # bedoo internal version, e.g. 20.0.0.1.0
├── CHANGELOG.md
├── bin/bedoo                   # one CLI on the host: dev build|up|down|logs|shell|psql|odoo|test,
│                               #   sources, backup|restore, upgrade
├── .env.example                # ports, DB password, image tag (copied to .env, which is git-ignored)
├── .bedoo-denylist             # git-ignored: company-identifying terms checked by the pre-commit hook and CI
├── setup/
│   ├── host-podman.sh          # once per dev host: checks podman/subuid/fuse-overlayfs, writes storage.conf (overlay)
│   ├── 00-system.sh            # runs INSIDE the image build: apt deps, fonts, locales, postgresql-client-17, wkhtmltopdf
│   ├── 10-python.sh            # runs INSIDE the image build: venv /opt/bedoo/venv with Odoo + OCA requirements
│   ├── 30-sources.sh           # git-aggregator: fetch Odoo + OCA + forks at pinned refs into src/
│   └── 40-config.sh            # renders config/odoo.conf.tmpl
├── repos.yaml                  # git-aggregator spec: odoo 20.0 @sha, OCA repos @sha, own forks/PR merges
├── requirements.txt            # extra python deps of OCA modules, pinned
├── config/company/             # git-ignored except example.conf / example.yaml (company-specific overlay and master data)
├── config/odoo.conf.tmpl       # addons_path, dbfilter, workers, proxy_mode, list_db=False,
│                               #   [bedoo] role / peppol_mode (absent = test; only prod sets prod)
│                               #   [bedoo] instance_id (unique per server, generated once, never copied)
├── addons/                     # bedoo's own modules
│   ├── bedoo_base/             # meta-module: depends on everything we deploy. Its version = bedoo version
│   │   └── migrations/20.0.x.y.z/{pre,post}-migrate.py   # internal data migrations
│   └── bedoo_be_*/             # own extensions (e.g. NBB filing helper, bank-specific match rules)
├── container/
│   ├── Containerfile           # FROM debian:trixie-slim@sha256:…; stage "dev" (sources bind-mounted),
│   │                           #   stage "prod" (src/ + addons/ baked in)
│   ├── pod-dev.sh              # podman pod logic behind `bedoo dev …`
│   └── quadlet/                # production units (.pod/.container/.volume) for podman ≥ 4.4 on Debian 13 hosts
└── .github/workflows/          # ci.yml (lint, denylist, build, tests) and release.yml (tagged prod image + release notes)
```

### Runtime: Debian 13 containers everywhere
- **One image, two stages.** The `dev` stage holds the OS, Python 3.13 and the venv. `src/` (Odoo + OCA) and `addons/` are bind-mounted from the host, so edits are live (`dev_mode=reload,xml`). The `prod` stage copies the same trees in at the pinned refs.
- **PostgreSQL** runs in its own container: the official `postgres:17-trixie` image, pinned by digest, with data in a named volume.
- **Dev pod `bedoo-dev`:** `bedoo-dev-db` and `bedoo-dev-odoo` share a network namespace (`db_host=localhost`). Ports `127.0.0.1:8069`, `8072` (longpolling/websocket) and `5678` (debugpy). Named volumes `bedoo-dev-pgdata` and `bedoo-dev-data`. `--add-host peppol.api.odoo.com:0.0.0.0` blocks Odoo's Peppol prod endpoint at network level. The pod runs with `--userns=keep-id:uid=1000,gid=1000`, so files in the bind mounts keep the developer's uid.
- **Host prerequisites:** podman, rootless (subuid/subgid), fuse-overlayfs, git, python3 and openssl. Nothing Odoo-specific is installed on the host.

### Company-neutral repository
The repo and everything it generates (images, modules, data files, docs, CI output) are **company-neutral**. No company name, VAT/KBO number, IBAN, Peppol ID, Ponto or Peppol-provider credential, host name or e-mail address appears in committed files.
- **Company-specific config lives in git-ignored files.** It can sit inside the working tree but is never committed:
  - `config/company/<name>.conf`: an Odoo-style ini overlay merged into `odoo.conf` by `setup/40-config.sh`. It holds `bedoo_*` server options and `dbfilter`.
  - `config/company/<name>.yaml`: company master data used by a first-run setup command (`bedoo company apply <name>`). That data is the legal name, VAT/KBO numbers, address, bank journals and IBANs, Peppol participant IDs, and document layout and logo paths. Secrets are referenced, never stored inline.
  - `.gitignore` contains `config/company/*` with the exceptions `!config/company/example.conf` and `!config/company/example.yaml`. Those two are committed templates with placeholder values (`Example BV`, `BE0123456789`).
- **The image never contains company config.** Company files are bind-mounted (dev) or delivered as a podman secret or volume (prod), so one image serves any company.
- **Module data is generic.** `bedoo_*` modules ship no company records. Company data enters only at runtime through `bedoo company apply` or the UI.
- **Guard rail:** a pre-commit hook and a CI step grep the staged diff and build outputs against a **local, git-ignored denylist** (`.bedoo-denylist`, one term per line, such as company names, VAT numbers and domains). The list itself is never committed, since it would leak what it protects. CI gets the list from a secret.

### CI and releases (GitHub Actions)
Added at the end of Phase 1, once the image, tooling and `bedoo_base` exist, and extended in every later phase.
- **`ci.yml`**, on push and pull request:
  - **Lint:** pre-commit (ruff, ruff-format, xml/yaml/whitespace checks, shellcheck on `bin/` and `setup/`), `bash -n`.
  - **Company-neutrality check:** `tools/check-denylist.sh` runs on the diff and on the built image's file tree. The denylist comes from a repository secret, never from a committed file.
  - **Build:** the `dev` and `prod` targets of `container/Containerfile`, using podman or buildah on `ubuntu-latest`, with a layer cache.
  - **Test:** fetch sources (`bedoo sources`), start the pod (PostgreSQL 17 plus the image), then run `bedoo db init` and `bedoo test` for every bedoo module, and the OCA modules pinned in `repos.yaml`.
  - **Smoke:** `/web/login` answers. The Peppol guard and binding tests pass. A backup and non-prod restore round-trip yields a new `database.uuid`.
  - **Network guard:** the Peppol prod endpoint is blocked in CI (`--add-host`).
- **`release.yml`**, on a tag `v<VERSION>` (e.g. `v20.0.0.1.0`):
  - check that the tag equals `VERSION` and the `bedoo_base` manifest version.
  - rerun the full CI.
  - build the `prod` image and push it to a **private** registry (GHCR) as `bedoo:<VERSION>` plus an immutable digest.
  - generate an SBOM and the pip-freeze and source-pin list (`repos.yaml` shas, base image digests).
  - create a GitHub release with notes from `CHANGELOG.md`.
  - production hosts pull the tagged image (`bedoo upgrade <tag>`) and never build.
- **Repo hygiene:** branch protection on `main` (CI green), Dependabot or Renovate only for GitHub Actions versions, and a weekly scheduled CI run to catch upstream breakage of the pinned sources.

### Design principles
- **Idempotent setup scripts.** Each `setup/NN-*.sh` can run repeatedly. They run inside the image build, so dev, CI and production get identical environments.
- **Everything pinned.** The Odoo commit, every OCA repo commit and the Python packages are pinned. A bedoo release is a git tag, and the tag fully determines what is deployed.
- **Ported modules live in our own forks**, developed on `20.0-mig-<module>` branches and merged into the fork's `20.0-bedoo`, whose commit `repos.yaml` pins. **Nothing is pushed or proposed upstream to OCA automatically.** Submitting a port as an OCA PR is a separate, explicit decision per module, taken by the operator. If an equivalent port lands upstream on its own, `repos.yaml` can switch to the OCA branch.
- **One meta-module, `bedoo_base`.** Its `depends` list is the definitive list of installed apps. Adding a feature later (stock, crm, project and so on) means adding a dependency, bumping the version and running `bedoo upgrade`.

### Update and migration flow (`bedoo upgrade <db>...`)
1. `bedoo backup`: `odoo db dump` (zip with the filestore), timestamped and kept per retention policy. Restores go through `odoo db load` only; see the Peppol identity guard in Phase 3b.
2. `git checkout <tag>`, then build or pull the image `bedoo:<tag>`. In dev, `bedoo sources` also runs `gitaggregate`.
3. Run `click-odoo-update` in a one-off container of the new image. It updates the addons whose source hash changed (the baseline is stored at `bedoo db init`), and Odoo runs the `migrations/<version>/` scripts of every module whose version increased, `bedoo_base` included.
4. Smoke test: log in, render a test invoice, compute the VAT MIS report.
5. Restart the pod on the new image. If anything failed, `bedoo restore <backup>` and start the previous image tag again.

Implemented for dev in Phase 1 (`bedoo upgrade <db>...`): steps 1 and 3, with guards that refuse a stale image (label `bedoo.inputs`), sources off their pins and a `bedoo_base` downgrade. The production variant, which pulls the tagged image instead of building, comes with Phase 5.

A **major** upgrade (Odoo 20 → 21) is a separate procedure through OCA **OpenUpgrade**. It is not part of `bedoo upgrade`.

---

## 2. Phases

### Phase 1: dev instance on this machine, in containers (days)
1. **Host podman storage: switch from vfs to overlay** (`setup/host-podman.sh --reset`). The switch needs `podman system reset`, which deletes everything in the store. On this host that is fine: the existing images are irrelevant and are not kept.
2. `git init` and create the repo layout above. Contents of the first version (`VERSION` 20.0.0.1.0):
   - `repos.yaml` pins `odoo/odoo` 20.0 @ `56b728b2`, plus OCA `mis-builder` @ `70560de5`, `server-ux` @ `aaf46cb0`, `reporting-engine` @ `945204c0` and `l10n-belgium` @ `e8191ef9`, all 20.0 as of 2026-12-17. These are fetched now so the MIS dependencies are in place for Phase 2.
   - Base images: `debian:trixie-slim@sha256:8aa5a7bf…` and `postgres:17-trixie@sha256:2c8b5bd9…`.
   - Odoo 20's `requirements.txt` already pins Trixie versions (e.g. psycopg2 2.9.10, lxml 5.4.0, gevent 24.11.1), so the venv uses Debian 13's Python 3.13 as is.
3. `bedoo dev build` builds the image, `bedoo sources` fetches `src/`, and `bedoo dev up` starts the pod.
4. Create DB `bedoo_dev` (with demo data) and `bedoo_test` (without) with `bedoo db init`, which runs `odoo db init --country BE` **before** installing `bedoo_base`, so the company gets l10n_be's `be_comp` chart and not Odoo's generic one. It pulls in `l10n_be`, `account`, `purchase` and `account_edi_ubl_cii`. `account_peppol` and `purchase_edi_ubl_bis3` auto-install with them. Purchase is limited to outgoing POs, so `purchase_stock` stays out. `bedoo_base` sets `account_peppol.edi.mode = test` and installs the **Peppol prod guard** (see Phase 3b).
5. Copy `config/company/example.*` to a git-ignored `config/company/<name>.*`, fill it in, and run `bedoo company apply <name>`. It configures the KBO number, VAT number, BE chart of accounts, fiscal positions (BE, intra-EU reverse charge, export outside the EU), document layouts NL/FR/EN.
6. Register the dev company on the **Peppol test network** (`test` mode, using the test participant ID agreed for dev), then send a UBL BIS 3 invoice between two test companies and receive one back.

**Phase 1 status: done** (20.0.0.1.0), except step 6: the test-network registration is in progress under Phase 3b, and sending and receiving between test companies is still to do.

**Phase 1 is done when:**
- the image reports Python 3.13.x and psql 17.
- `http://127.0.0.1:8069/web/login` answers.
- `bedoo_base` installs on `bedoo_test` without ERROR lines, and its tests pass.
- a BE invoice with 21% VAT prints to PDF and exports UBL BIS3 XML.
- `company._get_peppol_edi_mode()` returns `test`. Forcing `account_peppol.edi.mode = prod` raises the bedoo guard error. Inside the container, `peppol.api.odoo.com` does not resolve.
- a purchase order can be confirmed and sent to a supplier by email (PDF), and a vendor bill can be created from it.
- data survives `bedoo dev down` and `up`.
- `bedoo backup` and `restore` round-trip, and the restored clone has a **new `database.uuid`** and no Peppol proxy users or keys.
- `podman info` reports the `overlay` storage driver.

### Phase 2: port the OCA stack to 20.0 (weeks, the bulk of the work)
Port in dependency order. Start from the existing 19.0 and 20.0 PRs where one exists. Run `odoo-module-migrator` for the mechanical part, then fix by hand and write tests.

| # | Module | Why |
|---|---|---|
| 1 | `account_reconcile_model_oca`, `account_reconcile_oca` | Community has no reconciliation UI; daily bank processing needs it |
| 2 | `account_statement_import_coda` (l10n-belgium) and `account_statement_import_online_ponto` (bank-statement-import) | Bank feed for any Ponto-connected bank: Ponto as the primary source, CODA as the always-available fallback. A 19.0 PR exists for CODA; `account_statement_import_online` is already on 20.0. |
| 3 | ~~`l10n_be_partner_identification`~~ | Dropped: Odoo 20 core covers KBO numbers (`additional_identifiers`) |
| 4 | `mis_builder` (20.0 PR #842), `l10n_be_mis_reports` (20.0 PR #290 + VAT grid fix) and `l10n_be_mis_reports_xml` | Quarterly VAT return and its Intervat XML export |
| 5 | `l10n_be_vat_reports` | Annual client listing and intra-EU listing |
| 6 | `account_financial_report` | GL, trial balance, aged receivables and payables |
| 7 | `account_asset_management` | Depreciation models |
| 8 | `account_payment_order`, `account_banking_pain_base`, `account_banking_sepa_credit_transfer` | Supplier payment batches: a pain.001 file uploaded to the bank, and the basis for Ponto payment initiation (Phase 3) |
| 9 | `l10n_be_intrastat_product` | Only if the company's intra-EU trade crosses the Intrastat thresholds |

Each port needs green tests on 20.0 before it goes into `repos.yaml`. Ports stay in our own forks; upstream submission happens only on explicit request.

**Upstream status on 2026-12-17, and how Phase 2 is carried out:**
- Most items have an open 20.0 migration PR at OCA:
  - `account_reconcile_oca` #1049
  - `account_statement_import_online_ponto` #1094
  - `account_financial_report` #1584
  - `account_asset_management` #2408
  - `account_payment_mode` #1635, `account_payment_order` #1636, `account_banking_pain_base` #1638, `account_banking_sepa_credit_transfer` #1675
- `account_statement_import_{base,file,online}` are already on 20.0. *Correction:* `l10n_be_mis_reports` and `mis_builder` are present on OCA 20.0 but marked `installable: False`. They come from the 20.0 PRs #290 (l10n-belgium) and #842 (mis-builder), so mis-builder is forked too.
- Our own ports:
  - `account_statement_import_coda`, from 19.0 PR #299. Its dependency `pycoda` imports as `coda`.
  - `l10n_be_mis_reports_xml`, from 19.0 PR #294, together with `report_xml` from reporting-engine 19.0.
  - `l10n_be_vat_reports`, from 18.0.
- `l10n_be_partner_identification` is **dropped**: Odoo 20 core stores the KBO number itself (`res.partner.additional_identifiers`, `BE_EN`), which `bedoo_base` already uses.
- All of this lands in forks under bedoo's owner, branch `20.0-bedoo` (see docs/conventions.md, "OCA forks"). Item 9 (Intrastat) stays conditional.

**Phase 2 status, 2026-12-17: done, with items 1 to 8 in `bedoo_base` 20.0.0.2.0.**
- 443 tests pass together on a fresh BE database (`bedoo test all`, also in CI). The functional checks below are now regression tests in `bedoo_base/tests/test_flow_*.py`:
  - CODA imported twice creates no duplicates.
  - SEPA pain.001.001.03 validates against its schema.
  - Trial balance and aged balance render as HTML, PDF and xlsx.
  - An asset depreciates and posts.
  - VAT grids come out right, and the Intervat VAT XML and the client and intra-EU listings validate against the official Intervat XSDs.
- Our own fixes on top of upstream:
  - `l10n_be_mis_reports`: every VAT grid was 0, because it used signed tax tags that no longer exist. Probably also broken upstream on 18.0 and 19.0; not reported upstream.
  - `account_reconcile_oca`: 4 fixes.
  - `account_asset_management`: 3 fixes.
  - SEPA: a field-visibility fix.
  - `mis_builder`: a test made independent of user groups.
  - `l10n_be_mis_reports_xml`: grid 00 lost its `GridNumber`, and a nil quarter gave an empty `Data`. Both made the file invalid against the Intervat XSD.
- Open follow-ups:
  - *Accountant review* of the VAT return, the listings and the chart before relying on them.
  - Intervat VAT XML: grid 91 (the December advance) is not in the v0_9 schema's grid list, so a return with grid 91 filled will not validate. Ask the accountant whether to drop the wizard field. A grid that nets negative in a quarter also gives an invalid file (the schema only allows positive amounts); the export doesn't guard against it.
  - `account_asset_management`: read-only accountants can't open the Financial Assets report (the group can't read assets, profiles and lines). Billing users and administrators can.
  - ~~Belgian structured communication (`+++…+++`) goes into SEPA `Ustrd`, not `Strd/CdtrRefInf`.~~ Done in Phase 3 (`bedoo_sepa_be_structured`).
  - `account_asset_management`:
    - A credit note on an asset bill creates a negative asset.
    - Bills posted in bulk, from the dashboard or by the cron create no asset.
    - Open upstream.
  - `account_reconcile_oca`: the kanban card doesn't refresh after unreconcile.
  - `account_financial_report`: upstream wants the 19.0 views refactor (#1589) folded in.
  - ~~The browser tours (9 in `account_financial_report`) and the reconcile JS tests don't run: there is no Chrome in the image.~~ Done in Phase 3c: the tours run; the reconcile HOOT JS tests wait for `bedoo test ui`.
  - Company data: pain.001.001.09 needs the company address, and some banks may want the KBO number as the SEPA initiating-party id. Both go in the company config.
  - When OCA merges these PRs, rebuild `20.0-bedoo` from OCA 20.0 plus our remaining commits, rather than merging on top.

**NBB annual accounts.** No OCA module generates the NBB/CBSO XBRL filing. The plan has two steps:
- Phase 2: `l10n_be_mis_reports` provides the legal P&L and balance sheet layouts. Filing goes through the NBB web application, either by us or by the accountant.
- Later: an own `bedoo_be_nbb_xbrl` module that exports the micro or abbreviated model as XBRL. Decide this with the accountant, since filing is often done by them anyway.

### Phase 3: Bank integration (Ponto primary, CODA always available)
**Bank-agnostic.** The feed works with **any bank Ponto connects to**, which covers most Belgian and many EU banks. It has been verified with a Belgian bank. Nothing in bedoo is specific to one bank: banks, accounts and Ponto credentials are runtime configuration (the company config and the provider records). Ponto is run by Isabel Group, has a PSD2 licence and is regulated by the NBB. Banks without Ponto support use the CODA fallback; most Belgian banks deliver CODA.

**Sources:**

| Function | Primary | Fallback (always kept working) |
|---|---|---|
| Fetch transactions | OCA `account_statement_import_online_ponto`: Ponto's API for custom integrations (`api.myponto.com`), scheduled pull per journal | Manual CODA export from the bank, imported with OCA `account_statement_import_coda` (or through Isabel) |
| Pay suppliers | Payment initiation through Ponto (bulk payments) from a payment order | pain.001 SEPA file from `account_banking_sepa_credit_transfer`, uploaded in the bank's online banking |

Both fallbacks stay installed, tested and documented in every release. CI runs the CODA import test on every build, so a Ponto outage or a dropped Ponto subscription never blocks bookkeeping.

**Duplicate filtering. Verified in the OCA 18.0 code:**
- ✅ **Within one source, duplicates are filtered automatically.** Each statement line gets a `unique_import_id`, prefixed with the account number and journal (`account_statement_import_base`), and there is a SQL `unique` constraint on it.
  - Ponto uses Ponto's transaction ID, so overlapping fetch windows never duplicate.
  - CODA uses `<coda seq>-<old bal date>-<new bal date>-<bank ref>-<txn ref>-<txn date>`.
  - Both the file import and the online import skip lines whose ID already exists. Re-importing the same CODA file is therefore harmless.
- ❌ **Across sources, duplicates are NOT filtered.** The same bank transaction gets a Ponto UUID through Ponto and a CODA-derived ID through CODA. If both are imported for the same period, the line is booked twice.
- ⚠️ CODA dedup also depends on the CODA sequence number and the balance dates. A bank-*regenerated* file with a different sequence for the same day would not be recognised.

**Own module `bedoo_bank_dedup`** (depends on `account_statement_import_base`):
1. **One active feed per journal and period.** Each bank journal stores `primary_feed = ponto` plus a *covered-until* date, updated by the Ponto fetch. A CODA import into that journal goes into **compare mode** for every line dated within the Ponto-covered range. Lines outside that range, such as during a Ponto outage, are imported normally.
2. **Cross-source matcher** for lines in the overlap, matched on journal, amount, IBAN of the counterparty, value or execution date (±2 days) and the normalised communication or structured reference (`+++…+++`), plus end-to-end ID or bank reference where both sources carry one.
   - Exactly one match: skip, and store the CODA ID as an alias on the existing line, so a later re-import also skips it.
   - No match: import the line (Ponto missed it).
   - Ambiguous: create the line in a "possible duplicate" review state, never deleted automatically. The user decides.
3. **CODA as the control statement.** CODA carries the bank's official opening and closing balances. In compare mode, the CODA balances are checked against the journal's computed balance for that date, and any gap is reported. A monthly CODA import therefore reconciles the Ponto feed against the bank's legal statement.
4. Tests: an overlapping Ponto and CODA period gives zero duplicates and a matching balance. A Ponto gap filled by CODA imports only the missing lines. Ambiguous cases land in review.
5. *To verify with real data:* which Ponto attributes (`internalReference`, `endToEndId`, `remittanceInformation`, `valueDate`) each bank actually fills. The match keys are configurable per bank journal, with a sensible default, and bank-specific rules stay data, not code.

**Payment initiation through Ponto.** No OCA module exists, not even on 18.0. Own module `bedoo_ponto_payment` on top of `account_payment_order`:
- it sends a confirmed payment order to Ponto as a bulk payment.
- the user then authorises it at the bank through Ponto's redirect flow, since PSD2 requires strong customer authentication by a signatory.
- status polling marks the order as uploaded or done.
- If Ponto rejects it or is unavailable, the pain.001 file export remains one click away.

*To confirm per bank with Ponto:* bulk payment support for that bank's accounts (support varies by bank), and the Ponto plan or cost for payments.

**Setup:** a Ponto organisation account with the company's bank accounts linked (any Ponto-supported bank, several banks possible), and the credentials (client ID and secret) of a Ponto *custom integration*, stored in the provider record, never in git. The integration's scope is chosen in the Ponto dashboard: "AIS" for the feed, "AIS & PIS" to pay, which also needs Isabel's verification of the organisation. This is not Ponto Connect (`api.ibanity.com`, the third-party-provider product with certificates and user tokens). Sandbox or live is decided by the credentials, not the URL. Use the Ponto sandbox for dev and test, and live credentials only on the production server. This follows the same rule as Peppol: a non-prod `bedoo restore` also **purges the Ponto credentials** and deactivates the online providers.

**Phase 3 status, 2026-12-17: built, in `bedoo_base` 20.0.0.3.0.** All Ponto calls are mocked in the tests; the check against the Ponto sandbox is below.
- `bedoo_sepa_be_structured`: a valid Belgian structured communication on a bill paid to a **Belgian** IBAN goes into pain.001 (.03 and .09) as `Strd/CdtrRefInf` (SCOR, issuer BBA, 12 digits). A wrong check digit or a foreign creditor stays free text (`Ustrd`). Manual entries are validated, structured lines are never grouped.
- `bedoo_bank_dedup`: per-journal primary feed (Ponto) with an automatic, never-receding covered-until date. CODA lines in the covered period are matched against Ponto lines, and late Ponto lines against CODA lines: amount, date ±2 days, counterparty account, communication (structured or free), end-to-end id; keys configurable per journal. One clear match → skipped and kept as an alias (re-imports stay idempotent); anything unclear → "Possible duplicates" review, never deleted automatically. Every CODA import checks the bank's closing balance against the books and reports any gap. A CODA import no longer unlinks a Ponto journal from its provider (upstream behaviour).
- `bedoo_ponto_payment`: a confirmed payment order becomes one Ponto SEPA bulk payment; the signatory signs at the bank through Ponto's redirect; a return route, a 30-minute cron and a refresh button follow the status. Accepted → order uploaded and payments posted (bank-statement reconciliation still confirms them); rejected or cancelled → back to open, retry or file. Guards both ways against paying twice (no file while Ponto may pay, no Ponto once a file was generated). Refuses to send when the provider was purged (non-prod restore).
- Decided: an order counts as paid at Ponto's first `accepted-*` status (as when a pain.001 upload is confirmed); bank-statement reconciliation still confirms each payment.
- **Verified against the Ponto sandbox (2026-12-17, `bedoo_dev`):**
  - A custom integration's client credentials give a token with scope `ai pi` (feed and payments).
  - Feed: all 12 sandbox transactions imported into a Ponto journal, summing to Ponto's current balance; a repeat pull adds nothing. Ponto fills `endToEndId`, `internalReference`, `valueDate` and `remittanceInformationType` on every sandbox transaction; `counterpartReference` on most (sandbox data is random, so this says nothing about real banks).
  - Payments: a bill with `+++123/4567/89002+++` to a Belgian IBAN became a BBA payment line; Ponto accepted the bulk payment with the 12-digit structured remittance; signing on Ponto's page with the sandbox code and the return to `http://localhost:8069/bedoo_ponto_payment/return/<id>` worked (a plain-http localhost `redirectUri` is accepted); status went `unsigned` → `pending` → `accepted-customer-profile`, the order became uploaded and the bill paid.
  - The sandbox does not book the executed payment as a transaction, so reconciling it against the statement can only be checked with a real bank.
  - OCA quirk: for some transactions the line date is a day after the statement's date (UTC vs Brussels time); harmless for dedup (±2 days), to look at.
- Open, to verify in the Ponto sandbox and with real bank data:
  - which Ponto transaction attributes each bank fills (end-to-end id, internal reference, structured remittance, value date, counterpart reference); tune the dedup keys per journal. Bank fees without keys land in review until "accept amount and date alone" is set.
  - with a real bank: how the structured remittance reaches the creditor, per-bank bulk and future-dated support, PIS cost and organisation verification.
  - a lost response right after sending a bulk payment: the message should say "check at Ponto first" before suggesting the file.
  - the primary feed is set per journal by hand; the company config could set it.
  - two identical payments on the same day both go to review (conservative).

### Phase 3b: Peppol through Odoo's access point (test everywhere, prod only on the production server)
The company stays on its **current Peppol provider** for live Peppol traffic until the production go-live. Odoo's `account_peppol` is the target.

**The rule:** never connect to Odoo's Peppol **prod** endpoint, except from the final production server. The default is always `test`.

**Guard in `bedoo_base`, which is always installed.** It is defence in depth, because Odoo itself defaults to `prod`:
1. **A server-level switch, not a DB setting.** `odoo.conf` section `[bedoo]`, key `peppol_mode` (written as `bedoo_peppol_mode` below), read by `bedoo_base` with configparser. Odoo logs a warning for unknown keys in `[options]`, which is why the keys live in a separate section; see `docs/conventions.md`. It defaults to `test` when absent. Only the production config template sets `prod`. A database copied to another server therefore never inherits prod.
2. **Mode override:** `res.company._get_peppol_edi_mode()` returns `test` (or `demo` where explicitly chosen) whenever `bedoo_peppol_mode != prod`. Every connector call and registration derives its URL from this method (`PeppolIAPConnector.__init__`, `_create_connection`, partner lookups).
3. **Hard stops:**
   - With `bedoo_peppol_mode != prod`, these raise a `UserError`: creating an `account_edi_proxy_client.user` with `proxy_type` peppol and `edi_mode='prod'`, any `PeppolIAPConnector` whose `base_url` is `https://peppol.api.odoo.com`, and an existing prod proxy user making requests.
   - At module install and upgrade, `account_peppol.edi.mode` is forced to `test` unless `bedoo_peppol_mode = prod`.
4. **Network level, dev and CI only:** the dev pod adds `--add-host peppol.api.odoo.com:0.0.0.0`, so a code path that slips past the guard fails instead of reaching prod.
5. **Peppol identity = `database.uuid`. Clones must never reuse it.**
   - *Background, verified in the 20.0 source:* `account_peppol` and `account_edi_proxy_client` send `database.uuid` as the identity of the Peppol connection (`_get_iap_params`, `_create_connection`, the auth controller). The connection's private key and refresh token are stored in the DB (`certificate.key`, `account_edi_proxy_client_user`).
   - *How clones keep the uuid:* Odoo only generates a new uuid on `odoo db duplicate` and on `odoo db load` in its default copy mode (`ir.config_parameter.init(force=True)`). A plain `pg_restore` or `createdb -T` keeps it, and so does `odoo db load --move`. **`odoo neutralize` does not change the uuid either.** A clone made any other way would present itself to Odoo's access point as the production database.
   - **Layer A, tooling: backup and restore go through Odoo's own path only.** `bedoo backup` = `odoo db dump` (zip with filestore). `bedoo restore` = `odoo db load`, never raw `pg_restore`:
     - **Non-prod restore** (default, any server without `bedoo_peppol_mode = prod`): `odoo db load --neutralize`, in copy mode, which gives a **new uuid** and a new `database.secret`. Then, before the server starts:
       - **purge the Peppol identity:** delete all Peppol-type `account_edi_proxy_client_user` rows and their `certificate.key` records, and run `_reset_peppol_configuration()` on every company, which clears the migration key and sets the state to `not_registered`.
       - force `account_peppol.edi.mode = test`.
       - **purge bank credentials:** clear the Ponto client ID and secret and the tokens on every online bank statement provider, and deactivate the providers. Neutralize already stops the crons.
       - log the old and new uuid.
     - **Prod restore** (disaster recovery on the production server only): `odoo db load --move`, which keeps the uuid so the Peppol connection survives. `bedoo restore --move` refuses it unless the server's role is `prod`; the instance binding below then blocks Peppol calls if the server does not match.
   - **Layer B, runtime binding, which also catches clones made outside the tooling:**
     - Every server gets a unique `bedoo_instance_id` (`[bedoo] instance_id` in `odoo.conf`), generated once per host or container deployment by `setup/40-config.sh`, never copied, and kept in `.env`.
     - When a Peppol connection is created, `bedoo_base` stores the binding `bedoo.peppol_binding = {database.uuid, database name, bedoo_instance_id, edi_mode}` in the DB.
     - The database name catches copies on the same server, such as `createdb -T` or a raw restore under another name, which keep both the uuid and the instance id.
     - A prod disaster-recovery restore therefore has to keep the same database name.
     - Before **every** Peppol proxy request (an override of `account_edi_proxy_client.user._make_request` and of `PeppolIAPConnector`) and in the Peppol crons, the stored binding is compared with the live `database.uuid`, the database name, and the `bedoo_instance_id` from `odoo.conf`.
     - On a mismatch, the request is **refused**. The Peppol crons skip with an error log, and a banner in Settings says "This database is a clone of a Peppol-registered instance; its Peppol identity belongs to `<instance>`".
     - The only way out is an explicit `bedoo peppol purge-identity`, which runs the same purge as above. There is deliberately no "adopt" button; re-binding on prod happens only through a prod restore.
   - This applies in **test** mode too: two dev clones sharing a test registration would steal each other's test traffic.
6. **Tests:**
   - each guard point raises without `bedoo_peppol_mode = prod`, and the default resolves to `test`.
   - with a changed `database.uuid` or `bedoo_instance_id`, every Peppol request and cron is blocked.
   - `bedoo restore` (non-prod) yields a new uuid and no Peppol proxy users or keys.

**Transition and fallback: Peppol XML exports from the current provider.** Until the cut-over, the current Peppol provider stays the live access point. It exports invoices as **Peppol BIS 3 (UBL) XML** files, and bedoo imports them. The current system and bedoo can then run **in parallel** on the same invoices, with no Peppol registration in Odoo.
- **Purchase invoices** received at the current provider → a Peppol XML export → **draft vendor bills** in bedoo (partner matched on VAT/KBO, embedded PDF attached).
- **Sales invoices** sent from the current provider or system → a Peppol XML export → customer invoices in a separate journal, **"Sales – imported"**. That journal keeps the **original invoice number**, so bedoo's own sales sequence is never touched or gapped.
- *Odoo base, verified in the 20.0 source:* `account_edi_ubl_cii` imports UBL into both sales and purchase journals, deciding invoice or credit note from the document. Odoo's own duplicate check (`duplicated_ref_ids`) is only a **warning** on vendor bills with the same partner and reference, not a block.

**Own module `bedoo_invoice_xml_import`:**
1. **Bulk import:** upload many XML files or a zip of a provider export. Each file goes to the right journal (sales or purchase) based on whether the company is the supplier or the customer in the UBL. The original XML stays attached.
2. **Hard deduplication across every invoice source:** a document key is computed from the UBL. The key is the direction, the supplier endpoint or VAT number, `cbc:ID`, `cbc:IssueDate` and the document type (invoice or credit note). It is stored on the move, under a unique constraint per company.
   - The same key is computed for invoices received through `account_peppol` after the cut-over.
   - Overlapping exports, re-imports, or an invoice that arrives through both the current provider and Odoo's access point around the migration date are therefore **skipped**, never booked twice.
3. **Import report:** imported, skipped as a duplicate (with a link to the existing move) and failed (with the reason).
4. **Optional automation:** The provider's export connectors (SFTP, or e-mail with UBL Peppol BIS 3.0) can deliver into a folder polled by a cron, or into a journal e-mail alias. Manual upload always works.
5. **Tests:** a sample provider export imports correctly, and importing it a second time creates nothing new.

**Roles of the parallel run:**
- **Before the cut-over:** the current system remains the **legal book of record**, so VAT returns and annual accounts come from it. bedoo is a **shadow ledger**, checked quarterly (VAT totals, open receivables and payables, bank balances) until the figures match.
- **After the cut-over:** bedoo becomes the book of record, and Odoo's access point carries Peppol traffic. XML file import stays installed as the **permanent invoice fallback**. If the access point is unreachable, or the migration has to be rolled back to the current provider, invoices still enter bedoo from exported Peppol XML files. Outgoing invoices can likewise be exported as UBL and sent through another channel.

**Phase 3b status, 2026-12-17: `bedoo_invoice_xml_import` built, in `bedoo_base` 20.0.0.3.0.**
- Bulk import of Peppol BIS 3 (UBL) files or zips, with an import report (imported, skipped as duplicate with a link, failed with the reason). Documents where the company is the supplier go to "Sales – imported" (a journal flagged "keep original number"; the company's own sales sequence is never touched) and are posted when the totals match the file; documents where it is the customer become draft vendor bills. The original XML and embedded PDF are attached.
- Hard deduplication on every UBL path (bulk import, journal upload, e-mail alias, `account_peppol` reception), hooked in `account.move._get_edi_decoder`: key = direction, supplier id (BE enterprise numbers normalised), `cbc:ID`, `cbc:IssueDate`, invoice or credit note; unique per company. Cancelled entries keep blocking until a manager releases them.
- Optional server-folder polling, confined to the `[bedoo] xml_import_root` directory of the server config (off when unset).
- Upstream `account_edi_ubl_cii` (265 tests): all pass on a bare `l10n_be` database. On the bedoo stack, 9 fail by design: they import the same file twice in one company, which `bedoo_invoice_xml_import` refuses. That suite is not in `bedoo test all`. The ~40 other failures seen earlier were a real bedoo bug, now fixed: OCA `account_payment_mode` emptied the company bank account on customer invoices without a payment mode (no IBAN on the PDF, no `PayeeFinancialAccount` in the UBL); `bedoo_base` now keeps it (`keep_partner_bank_without_payment_mode`, on by default).
- Follow-ups: a refused duplicate on the other paths leaves Odoo's empty draft (as for any decode failure); CII/Factur-X get no key; a guard against re-sending an imported sales invoice through Peppol; a customer credit note reusing an invoice number needs the separate credit-note journal.
- **Test-network registration (2026-12-17, `bedoo_dev`):** done for the operator's own company through Odoo's registration form. Findings:
  - Odoo requires identity verification (KYC) of a **legal representative** even on the test network (generic KYC page or itsme), and checks the identifier against the Belgian company register (KBO). A made-up company cannot register: an unregistered number fails, and a number with a valid check digit belongs to a real organisation. Test registrations are therefore always for the real company, verified by its representative, which also rehearses the production cut-over.
  - Result: one Peppol connection in **test** mode, no prod connection, state `smp_registration` (activation by Odoo's SMP can take a day); the bedoo identity binding was stored and matches. No migration key was involved, so the live registration with the current provider is untouched.
  - Next: once active, send a test invoice to and receive one from another test participant, check delivery statuses and the import of received UBL (including the `bedoo_invoice_xml_import` document key on Peppol reception).

**Testing before go-live (test mode):** register on the Peppol test network, send invoices to and receive them from a second test company, check delivery statuses, import received UBL as draft vendor bills, and check partner Peppol lookups (test SML `acc.edelivery`).

**Cut-over: the Peppol migration, performed once, on the production server only:**
1. Ask the current provider for a **migration key** for every participant ID of the company (`0208:<KBO>`, and `9925:BE<VAT>` if registered).
2. Deploy production with `bedoo_peppol_mode = prod` in its `odoo.conf`. This is the only place it is ever set.
3. In Settings > Accounting > Peppol, enter the migration key and register. Odoo's SMP takes over the participant.
4. Check with an SMP/Peppol directory lookup that the participant now resolves to Odoo's access point. Then send a first real invoice and receive one.
5. Keep the current provider's account read-only for stragglers and for the legal archive of earlier invoices (retention).
6. **Rollback:** request a migration key from Odoo (Settings > Peppol) and re-register with the previous provider.

### Phase 3c: backend UI with OCA `web_responsive` and an environment ribbon
**Status (2026-12-20): built, in `bedoo_base` 20.0.0.4.0.**
- Done:
  - the OCA/web fork pinned (step 1);
  - `bedoo_base` depends on `web_responsive` and `web_environment_ribbon`, and `-u bedoo_base` installs both on an existing database (step 2);
  - the role-driven ribbon, with a test per role;
  - the smoke tour at desktop and phone size, and a regression tour for app icon clicks;
  - headless Chromium (Debian `chromium-headless-shell`, +545 MB) and `websocket-client`, in the dev image only, so the tours of `bedoo test all` run (step 3);
  - step 6 decided: upstream's user defaults are kept. A redirect to the app menu would contradict `web_responsive`'s own test of new users, and Discuss as landing page is fine;
  - docs (step 7).
- Pending:
  - `bedoo test ui` for the HOOT JS unit tests (not collected under `-u`) and the clickbot (step 4);
  - the manual check (step 5).

**Why:** Community 20's web client has no full-screen app menu (only the navbar's "all apps" dropdown) and is awkward on small screens. OCA `web_responsive` (LGPL-3) adds:
- the full-screen app menu with fuzzy menu search (Fuse.js), and optionally a redirect to it after login;
- sticky list headers and footers, a sticky form status bar, bigger list checkboxes;
- a mobile layout: compact control panel, view switcher, chatter and file viewer;
- dark-mode styles for its own parts (Odoo 20 core has a dark bundle, `web.assets_web_dark`);
- per-user settings on `res.users`: menu search type, app menu theme, redirect to home.

**Upstream state (checked 2026-12-17):**
- **Already merged on OCA/web 20.0**: #3679 (migration) and #3823 (fixes), version 20.0.1.0.1. Depends only on `web`, `web_tour` and `mail`; `excludes: web_enterprise`. No port is needed, unlike Phase 2.
- 19.0 fixes not yet on 20.0: two small SCSS fixes for the app menu when Odoo is installed as an app (PWA / standalone): `6fd2db6` (keep the menu above the view) and `f6971d7` (stacking). The manifest fix `bae133a` is already in 20.0.
- No open 20.0 PRs for the module. Open 19.0 PRs to watch: #3838 (no RPC while the web client starts), #3640 (app menu hides open chat windows), #3770 (forward ports from 18.0). Not taking #3703 (complete refactor).
- Its tests: Python (`test_ir_http`, `test_res_users`), one HOOT JS unit test (`apps_menu.test.js`) and a clickbot hook.

**Gap on our side: no browser in the image** (resolved by step 3: `chromium-headless-shell` in the dev image). Odoo's JS unit tests (HOOT), tours and clickbot need headless Chromium. Before step 3 the image had none, so no JS or UI test ran, neither locally nor in CI.

**Steps:**
1. **Fork** OCA/web under the forks owner (as in Phase 2). `20.0-bedoo` = OCA 20.0 + `[MERGE] 20.0-fix-web_responsive-standalone`, a branch with the two 19.0 SCSS fixes cherry-picked (later also `[MERGE] 20.0-fix-web_responsive-app-click`, OCA 18.0 #3654: no double navigation on app icon clicks). Pin it in `repos.yaml`; add it to the forks table in `docs/conventions.md`.
2. **Install everywhere:** `bedoo_base` depends on `web_responsive` and `web_environment_ribbon` (see below), and its version is bumped. `bedoo upgrade` installs the new dependency on existing databases; `test_installed_apps` checks for it.
3. **Browser for tests, dev/test image only:** Debian trixie's `chromium-headless-shell` in the `dev` target of `container/Containerfile`; `prod` stays without it. Measure the size cost. Check that Odoo 20's test runner works with trixie's Chromium version.
4. **Automated tests:**
   - `web_responsive`'s Python tests, and its HOOT test through Odoo's `WebSuite`, filtered to the module;
   - a bedoo smoke tour (`bedoo_base/static/tests/tours/`): log in → open the app menu → search "Invoices" → open the list (sticky header) → open a posted invoice (status bar, chatter) → open a purchase order. One desktop run and one mobile run (`MobileWebSuite`-style viewport);
   - the Odoo clickbot over our installed apps, once: it opens every menu and view and catches JS errors from any OCA module (reconciliation widget, MIS reports, payment orders) under the new layout. Too slow for every CI run, so run it on release tags or by hand (`bedoo test ui`).
   - CI: the build-test job uses the dev image (with Chromium) and runs the JS-tagged tests.
5. **Manual check** at desktop and phone widths, light and dark: the reconciliation widget (`account_reconcile_oca`), MIS report previews, payment order and Ponto forms, the Peppol send wizard, the CODA / XML import wizards, Settings › Peppol, and Discuss chat windows next to the app menu (#3640). Fix in our fork in OCA style (`[FIX] web_responsive: ...`), never upstream automatically.
6. **Defaults:** set the user preference defaults bedoo wants (e.g. redirect to the app menu after login) in `bedoo_base` data, `noupdate`.
7. **Docs:** README features/structure, CHANGELOG, conventions (forks table, `bedoo test ui`).

**Environment ribbon (decided 2026-12-17):** OCA `web_environment_ribbon` (OCA/web 20.0, AGPL-3) shows a corner ribbon on every backend page. bedoo drives it from the server's `[bedoo] role`, at runtime, not from stored settings:
- `dev` → "DEV" with the database name, `test` → "TEST" with the database name, each in its own colour; `prod` → no ribbon;
- because it reads `odoo.conf` on every page load, a production database restored on a dev or test server shows the ribbon at once, with no purge or setting needed, which complements the clone guards;
- `bedoo_base` depends on it and overrides `web.environment.ribbon.backend.get_environment_ribbon`; the module's own `ribbon.*` parameters are ignored;
- tests: one per role in Python, plus a check in the smoke tour that the ribbon is shown on dev.

**Other OCA/web 20.0 modules, not part of this phase:** `web_refresher`, `web_dialog_size`, `web_m2x_options`. Not `web_chatter_position`: it overlaps with `web_responsive`'s chatter handling.

**Risks:** the 20.0 module is young (merged 2026-10), so expect a few layout bugs with OCA modules that bring their own JS. Chromium adds a few hundred MB to the dev image. A core pin bump can break the module's patches on the web client; the smoke tour catches that.

### Phase 4: MCP inside Odoo (optional, after the accounting is stable)
Community 20 ships **no** MCP server. Verified in the 20.0 source @ `56b728b2`: the only MCP trace is the placeholder text `e.g. "Odoo MCP"` in the API-key dialog. Odoo's own MCP is in the Enterprise `ai` app and uses IAP credits.

**Decision (2026-12-17): MCP runs inside Odoo as modules, not as a separate container.** It ships in the same image, is upgraded by the same `bedoo upgrade`, and needs no extra deployment.

**Building blocks:**
- **OCA `ai_oca_mcp` + `ai_tool`** (OCA/ai, 19.0, AGPL-3), ported into our fork `ai` (`20.0-bedoo`, per-module `20.0-mig-*` branches, same rules as Phase 2). It provides:
  - the endpoint `POST /mcp/<server>`: JSON-RPC (`initialize`, `tools/list`, `tools/call`), plain JSON answers, no SSE, so it fits Odoo's synchronous workers;
  - tools defined as records (`ai_tool`), per MCP server;
  - personal keys that expire (90 days by default), are revocable and are stored hashed;
  - OAuth 2.1 for clients that only support that (claude.ai): clients register, an administrator approves, each user approves their own connection, enabled per server;
  - rate limits per key or connection, an answer size limit and a network allowlist;
  - tools that only run after a person has confirmed the call;
  - a log of every call.
- **Own module `bedoo_mcp`**, on top of it: the bedoo policy and the read-only hardening below.

**Port status (2026-12-17):** done in our fork `ai`, `20.0-bedoo` @ `31e9fc7`: current OCA **19.0** of `ai_tool` and `ai_oca_mcp` (not the open 20.0 PRs #138/#177, which port an older 19.0 without OAuth, scopes or limits; that first attempt is kept on `archive/*` branches).
- 19→20: `ir.model.access` and `ir.rule` became `ir.access`; `ai_tool`'s scope enforcement was rebuilt on `ir.access._get_access_context` / `_eval_context` and `_access_domain`, and the AI never reaches more records than the person.
- Two fixes kept on top of 19.0: a failed tool's pending writes were committed (non-flushing savepoint), and a body that isn't a JSON-RPC object got 200 instead of 400.
- 153 module tests and the 69 `bedoo_base` tests pass. Checked end to end in the pod: keys and expiry (401), `read` scope hiding a write tool, rate limit, network allowlist, OAuth discovery, unapproved clients refused tokens.
- Secrets (keys, OAuth tokens, codes) are stored as pbkdf2-sha512 hashes in raw SQL columns outside the ORM; keys expire after 90 days by default.

**Build status (2026-12-17):** `bedoo_mcp` 20.0.1.0.0 is built and tested, not yet a dependency of `bedoo_base`. Our fork `ai` `20.0-bedoo` @ `1cb6216` adds `ai_tool_read` (OCA 18.0 + #174, `20.0-mig-ai_tool_read`) as the read tools. Done: the read-only transaction for every read-only key and OAuth connection, `mcp_ro`/`mcp_rw` as the only owners, `ro`/`rw` scopes with the `rw` expiry, minimal write tools (`create_record`, `update_record`) on an allowlist with approval, `bedoo mcp status|enable-write|disable-write`, and the clone purge. Checked end to end in the pod. Open: the decision to install it through `bedoo_base`, write tools for actions (e.g. confirming a purchase order), and the production proxy and allowlist (Phase 5).

**What upstream does *not* guarantee, so `bedoo_mcp` must:**
- An AI scope's `read` ceiling is **declarative**: it hides tools that declare `need="write"`. A tool that declares nothing, calls `sudo()`, or writes while declaring `read` is not stopped, and the groups a scope keeps still carry their write rights. → the read-only cursor below is required, not optional.
- Everything runs in one read/write request transaction; MCP keys (`mcpk_…`) never trigger Odoo's read-only `ro_` path.
- The rate limit counts log rows: not atomic, and only `tools/call` is limited.
- The allowlist uses `remote_addr`: behind the reverse proxy it needs `proxy_mode`, and `web.base.url` must be right (OAuth discovery URLs).
- A key or OAuth connection of an administrator has full rights: `mcp_ro`/`mcp_rw` are the only users that may own keys.

**Read-only is the default, and a hard guarantee.** Odoo 20 runs every request carrying a read-only API key (`Bearer ro_…`) in a **read-only PostgreSQL transaction**, in the HTTP router for any route, not only JSON-2 (`odoo/http/router.py`, `request.bearer_readonly`). `ai_oca_mcp` authenticates with its own keys and its route is read/write (it writes the call log), so that guarantee does not apply to it as is. `bedoo_mcp` restores it:
- every `tools/call` made through a read-only key or OAuth connection runs in its own **read-only cursor** (`registry.cursor(readonly=True)`), so any write raises `ReadOnlySqlTransaction`, whatever the user's groups or the tool definition allow;
- the call log is written in a separate read/write transaction, after the call;
- keys and connections carry a scope, `ro` or `rw`; `ro` is the default for everything created, and an `rw` key always has an expiry (default 7 days).

**Two layers must both allow a write:**

| Layer | Read-only (default, always on) | Write (opt-in) |
|---|---|---|
| Odoo user | `mcp_ro`: groups `account.group_account_readonly`, plus read access to purchase | `mcp_rw`: groups `account.group_account_invoice` and `purchase.group_purchase_user`, widened only by explicit decision. **Archived (inactive) by default.** |
| Key or connection | scope `ro`: read-only cursor (above) | scope `rw`, only for `mcp_rw`, always with an expiry |
| Tools | read tools only (search, read, read_group, reports) | write tools (create, write, action methods such as confirming a PO) on a per-model allowlist, and **approval required** by default |

Switching write access with `bin/bedoo mcp …` (a thin wrapper around `bedoo.maintenance` methods, like `company apply`; no restart needed):
- `bedoo mcp status <db>` shows the MCP servers, their keys and connections with scope and expiry, and whether `mcp_rw` is active.
- `bedoo mcp enable-write <db> [--days N] [--models account.move,purchase.order]` unarchives `mcp_rw`, sets the write-tool allowlist and issues an `rw` key with an expiry.
- `bedoo mcp disable-write <db>` archives `mcp_rw`, revokes its keys and OAuth tokens **immediately**, and disables the write tools.

Guard-rails:
- Every write is attributed to `mcp_rw` in the chatter and tracking, so it stays auditable; the call log adds the key or connection used.
- Accounting lock dates and the restrict mode on posted entries still apply.
- **Clones:** MCP keys and OAuth clients, codes and tokens are credentials, like the Ponto ones. A non-prod `bedoo restore` purges them (`after_nonprod_restore`), so a copied database never answers with production's keys.
- Production: the reverse proxy exposes `/mcp/` only where needed, and the module's network allowlist restricts callers. MCP calls share Odoo's workers, which is fine at our volume; the rate limits keep it that way.
- The modules are not part of `bedoo_base` until Phase 4 is accepted.
- Tests: a read-only key cannot write even with a write tool and a user who could; an expired or revoked `rw` key is refused; `disable-write` cuts access at once; a non-prod restore leaves no MCP keys or tokens; the call log is written for read-only calls too.
- *Fallback, not chosen:* our own minimal `/mcp` route on Odoo's native API keys (read-only for free from the router), if the port turns out messy. It would mean rebuilding OAuth, approvals and rate limits ourselves.

### Phase 5: production and go-live
- Production runs the `prod` stage of the same image on Debian 13 hosts, under podman 5 and quadlet units (`container/quadlet/`), so systemd manages the pod. nginx or Caddy sits in front for TLS. Odoo runs with `proxy_mode`, `list_db=False`, `dbfilter` and multi-worker mode.
- Images are built in CI from a git tag and pushed to a private registry. Hosts pull a tag and never build.
- Backups: nightly `bedoo backup` (`odoo db dump`, zip with the filestore), stored off-site. Belgian law requires keeping accounting records for 7 years and VAT documents for 10 years, and the backups must cover that.
- Data takeover:
  - opening balances and open receivables and payables come from the current system.
  - invoices of the parallel period come in from the current provider's Peppol XML exports (`bedoo_invoice_xml_import`).
  - at least one full VAT quarter runs as a shadow ledger and is reconciled against the current system.
  - the accountant signs off before bedoo becomes the book of record.
- **Peppol migration** happens on the production server only, following the cut-over procedure in Phase 3b.

### Later
Activate the Community apps for stock, CRM, sales and quotations, and projects one at a time. Each becomes a dependency of `bedoo_base`, a version bump and a migration script where needed.

---

## 3. Risks and open questions

1. **Peppol migration from the current provider.** A participant ID can be registered on only one SMP at a time. The move needs a **migration key from the current provider**, entered in Odoo before prod registration; otherwise registration fails, or worse, incoming invoices get split between the two providers during the gap. To clarify with the provider in advance: how to request the key, how long it is valid, which IDs the company is registered under (`0208` KBO and/or `9925` VAT), and how long the provider account stays readable afterwards (archive, retention).
2. **Porting effort is the critical path.** It covers about 15 modules across 6 OCA repos. Some upstream ports may land during that time, so check upstream before starting each one.
3. **Odoo Peppol terms for Community.** Odoo's docs state that Peppol registration is free on Community, through IAP. Re-check the terms before go-live. Note that a database can only be connected through IAP while it can reach Odoo's servers.
4. ~~Target host~~: **decided**. Debian 13 containers for dev and production, and the host needs only podman. Dev hosts still on Debian 12 (podman 4.3) work, but have no quadlet.
5. ~~**GitHub org for the forks**~~: **decided**, same owner as bedoo (`BEDOO_FORKS_URL`). Open: which ports, if any, the operator later decides to offer upstream to OCA. The default is none: nothing goes upstream automatically.
6. **Role of the accountant:** NBB filing, VAT return filing, and review of the chart of accounts and fiscal positions.
7. **OSS / B2C EU sales:** if the company sells to consumers in other EU countries, OSS VAT handling must be added.
8. ~~wkhtmltopdf on trixie~~: **resolved.** The upstream patched-qt 0.12.6.1-3 *bookworm* `.deb` installs and runs on trixie, because trixie's `libssl3t64` and `libpng16-16t64` provide its dependencies. `wkhtmltopdf --version` reports "with patched qt". Debian 13 no longer ships its own `wkhtmltopdf`, so there is no distro fallback. The `.deb` is amd64-only, and its sha256 is pinned in `setup/00-system.sh`.
