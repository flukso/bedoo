# bedoo: shared conventions (Phase 1)

This is the single source of truth for names, paths and interfaces. Every script, the image and the modules follow it. Change it here first.

## Company neutrality (hard rule)
- No company name, VAT/KBO number, IBAN, Peppol ID, credential, host name or e-mail address goes in any committed file or build artefact.
- Use placeholders such as `Example BV` and `BE0123456789`.
- Company data lives only in git-ignored `config/company/<name>.{conf,yaml}`.

## Versions and pins
| Item | Value |
|---|---|
| bedoo version | `VERSION` file, e.g. `20.0.0.1.0` (also the `bedoo_base` module version) |
| Base image | `docker.io/library/debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0` |
| DB image | `docker.io/library/postgres:17-trixie@sha256:2c8b5bd9fc09bfde001dd6a6f7cd19294a20be098d555b64c945a1de8a233a49` |
| Odoo | `odoo/odoo` 20.0 @ `56b728b20e807dd9ac6dcdec63b668fb0ecfe02b` |
| OCA mis-builder | 20.0 @ `70560de5b61f9dd56cf9dc5b64c041c1c117935a` |
| OCA server-ux | 20.0 @ `aaf46cb05ee11e278924a72cdc6dab39c6fa489b` |
| OCA reporting-engine | 20.0 @ `945204c0e1efeb1d06138fd10ab61aa661284bf4` |
| OCA l10n-belgium | 20.0 @ `e8191ef9ac505f4a822b30c1419c644745be6af1` |
| wkhtmltopdf | 0.12.6.1-3 patched-qt, bookworm amd64 .deb (try on trixie first; fallback: Debian `wkhtmltopdf`) |

## Repository layout (host paths, relative to the repo root)
```
bin/bedoo                 host CLI (bash)
container/Containerfile   image; stages: base -> dev -> prod
container/pod-dev.sh      sourced by bin/bedoo: podman pod/container functions for dev
setup/00-system.sh        runs in image build: apt packages, locales, fonts, wkhtmltopdf, postgresql-client-17
setup/10-python.sh        runs in image build: venv /opt/bedoo/venv + pip install -r requirements/*.txt
setup/30-sources.sh       runs INSIDE a container: gitaggregate -c /opt/bedoo/repos.yaml (src bind-mounted)
setup/40-config.sh        runs on host: renders run/odoo.conf from config/odoo.conf.tmpl + .env + company overlay
setup/host-podman.sh      once per dev host: podman/subuid/fuse-overlayfs checks, storage.conf overlay
repos.yaml                git-aggregator spec -> src/odoo, src/oca/<repo>
requirements/odoo.txt     verbatim copy of Odoo's requirements.txt at the pinned sha (refreshed by `bedoo sources`)
requirements/bedoo.txt    extras: git-aggregator, click-odoo-contrib, debugpy, PyYAML, OCA python deps
config/odoo.conf.tmpl     template; ${VAR} placeholders from .env (envsubst-style)
config/company/example.conf, example.yaml   committed templates (placeholders only)
addons/bedoo_base/        meta-module + guards
.env.example              committed; copied to git-ignored .env
run/odoo.conf             git-ignored, rendered
src/                      git-ignored, fetched sources
backups/                  git-ignored
```

## Paths inside the container
| Path | Content |
|---|---|
| `/opt/bedoo/venv` | Python venv (Debian 13 python3.13); its `bin` is first on `PATH` |
| `/opt/bedoo/src/odoo` | Odoo source (dev: bind mount of `./src/odoo`; prod: copied in) |
| `/opt/bedoo/src/oca/<repo>` | OCA repos (same rule) |
| `/opt/bedoo/addons` | bedoo modules (dev: bind mount of `./addons`; prod: copied in) |
| `/opt/bedoo/repos.yaml` | dev: bind mount of `./repos.yaml` |
| `/etc/bedoo/odoo.conf` | rendered config (dev: bind mount of `./run/odoo.conf`, read-only) |
| `/var/lib/bedoo` | Odoo `data_dir` (filestore, sessions): named volume |
| `/usr/local/bin/odoo` | wrapper: `exec python /opt/bedoo/src/odoo/odoo-bin -c /etc/bedoo/odoo.conf "$@"` |

- Container user `odoo`, uid/gid 1000. The dev pod runs with `--userns=keep-id`, so bind-mounted files keep the host developer's uid.
- Default `CMD`: `odoo` (server). Exposed ports: 8069 (http), 8072 (gevent/websocket), 5678 (debugpy, dev only).

## Dev pod (rootless podman)
| Object | Name |
|---|---|
| Image | `localhost/bedoo:dev` (prod stage: `localhost/bedoo:<VERSION>`) |
| Pod | `bedoo-dev`, `--userns=keep-id:uid=1000,gid=1000` (maps the host user to the image's `odoo` user whatever the host uid, e.g. 1001 on GitHub runners), `--add-host peppol.api.odoo.com:0.0.0.0` (podman only allows both on the pod, not on member containers), publishes `127.0.0.1:${BEDOO_HTTP_PORT:-8069}:8069`, `127.0.0.1:${BEDOO_LP_PORT:-8072}:8072`, `127.0.0.1:5678:5678` |
| DB container | `bedoo-dev-db`, `--user 0:0` (so the entrypoint can initialise the data dir under keep-id), volume `bedoo-dev-pgdata` → `/var/lib/postgresql/data`, env `POSTGRES_USER=odoo`, `POSTGRES_PASSWORD=${BEDOO_DB_PASSWORD}`, `POSTGRES_DB=postgres` |
| Odoo container | `bedoo-dev-odoo`, volume `bedoo-dev-data` → `/var/lib/bedoo`, bind mounts `./src`, `./addons`, `./repos.yaml` (ro), `./run/odoo.conf` (ro), `./backups` |

Containers in the pod share the network namespace, so `db_host = localhost` and `db_port = 5432`.

## `.env` variables
| Variable | Meaning |
|---|---|
| `BEDOO_ROLE` | `dev` \| `test` \| `prod` (default `dev`) |
| `BEDOO_COMPANY` | name of the company overlay in `config/company/` (optional) |
| `BEDOO_DB_PASSWORD` | DB password (generated if missing) |
| `BEDOO_ADMIN_PASSWD` | Odoo master password (generated if missing) |
| `BEDOO_INSTANCE_ID` | UUID4, unique per server/deployment; generated once by `setup/40-config.sh`, never copied |
| `BEDOO_PEPPOL_MODE` | `test` (default) \| `demo` \| `prod`. Only allowed to be `prod` when `BEDOO_ROLE=prod` |
| `BEDOO_HTTP_PORT`, `BEDOO_LP_PORT` | host ports (8069/8072) |

## `odoo.conf`: the bedoo section
Odoo 20 accepts unknown keys in `[options]` but logs a warning for each one, so bedoo's own settings live in a **separate `[bedoo]` section**:
```ini
[bedoo]
role = dev
instance_id = <uuid4>
peppol_mode = test
```
`bedoo_base` reads it with `configparser` from the file at `odoo.tools.config['config']`, via the helper `odoo.addons.bedoo_base.tools.bedoo_config.get(key, default)`. Missing or unreadable section means role `dev`, `peppol_mode` `test` and no instance_id. Missing values always fall back to the safe side.

## `bedoo_base` Python interface used by `bin/bedoo` (through `odoo shell`)
- `env['bedoo.maintenance'].after_nonprod_restore()`: purges the Peppol identity, purges bank credentials (if the models exist), and sets `account_peppol.edi.mode` to the non-prod mode (`test`, or `demo` if configured). It returns and logs the current `database.uuid`. The old uuid can't be known inside the restored DB, so `bin/bedoo restore` reads it from the dump and compares.
- `env['bedoo.maintenance'].purge_peppol_identity()`: deletes the Peppol `account_edi_proxy_client.user` rows and their `certificate.key` records, runs `res.company._reset_peppol_configuration()`, and clears the `bedoo.peppol_binding` parameter.
- `env['bedoo.maintenance'].apply_company(vals: dict)`: applies `config/company/<name>.yaml`, parsed inside the container. The logo arrives as `vals['layout']['logo_base64']`.
  - An invalid VAT or KBO number raises a clear `UserError`.
  - `company_registry` maps to the partner's `additional_identifiers['BE_EN']`, because Odoo 20 has no `company_registry` field.
  - The chart template is loaded only if the company has none yet.
  - Banks are matched by IBAN. Running it again changes nothing.
- `env['bedoo.maintenance'].peppol_status()`: returns a dict with mode, binding and match state.

## `bin/bedoo` commands (Phase 1)
```
bedoo dev build                 build localhost/bedoo:dev (podman build --target dev)
bedoo dev up | down | logs | ps
bedoo sources                   run setup/30-sources.sh in a throw-away container; refresh requirements/odoo.txt
bedoo config                    run setup/40-config.sh
bedoo shell [db]                odoo shell
bedoo psql [db]
bedoo odoo <args...>            one-off `odoo <args>` in the pod (e.g. -d bedoo_test -i bedoo_base --stop-after-init)
bedoo test <module> [db]        odoo --test-enable --stop-after-init -i/-u <module>
bedoo db init <db> [--demo] [--country CC] [--lang xx_XX]
                                `odoo db init --country` (default BE, so l10n_be's be_comp chart is used),
                                then install bedoo_base; admin/admin on dev only
bedoo backup <db>               odoo db dump (zip incl. filestore) -> backups/<db>-<UTC timestamp>.zip
bedoo restore <zip> <db>        non-prod: odoo db load --neutralize (copy mode = new uuid) + after_nonprod_restore()
                                prod: odoo db load --move, only if BEDOO_ROLE=prod and the instance binding matches
bedoo company apply <name> <db>
bedoo peppol status|purge-identity <db>
```

## Peppol binding (`ir.config_parameter` `bedoo.peppol_binding`)
JSON `{database_uuid, database_name, instance_id, edi_mode, bound_at}`. It is written when a test or prod Peppol connection is created. Any difference in uuid, **database name** or instance id blocks Peppol traffic. The database name catches same-server copies (`createdb -T`), which keep both the uuid and the instance id. Consequence: a prod disaster-recovery restore (`--move`) must use the **same database name**.
