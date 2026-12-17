import json
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.account_peppol.tools.peppol_iap_connector import PEPPOL_PROXY_URLS

from ..tools import bedoo_config

_logger = logging.getLogger(__name__)

BINDING_PARAM = 'bedoo.peppol_binding'
# Demo users are mocked locally and carry no identity on the Peppol network.
BOUND_EDI_MODES = ('test', 'prod')


def _short(value):
    return (value or '-')[:8]


class AccountEdiProxyClientUser(models.Model):
    _inherit = 'account_edi_proxy_client.user'

    # -------------------------------------------------------------------------
    # Binding helpers
    # -------------------------------------------------------------------------

    @api.model
    def _bedoo_get_peppol_binding(self):
        raw = self.env['ir.config_parameter'].sudo().get_str(BINDING_PARAM)
        if not raw:
            return {}
        try:
            binding = json.loads(raw)
        except ValueError:
            _logger.error("bedoo: %s is not valid JSON; treating it as a mismatch", BINDING_PARAM)
            return {'invalid': True}
        return binding if isinstance(binding, dict) else {'invalid': True}

    @api.model
    def _bedoo_require_instance_id(self):
        if not bedoo_config.instance_id():
            raise UserError(
                self.env._(
                    "bedoo: this server has no instance id. Configure [bedoo] instance_id in the Odoo "
                    "config file (setup/40-config.sh generates one) before connecting to Peppol."
                )
            )

    @api.model
    def _bedoo_write_peppol_binding(self, edi_mode):
        self._bedoo_require_instance_id()
        binding = {
            'database_uuid': self.env['ir.config_parameter'].sudo().get_str('database.uuid'),
            'database_name': self.env.cr.dbname,
            'instance_id': bedoo_config.instance_id(),
            'edi_mode': edi_mode,
            'bound_at': fields.Datetime.to_string(fields.Datetime.now()),
        }
        self.env['ir.config_parameter'].sudo().set_str(BINDING_PARAM, json.dumps(binding, sort_keys=True))
        return binding

    @api.model
    def _bedoo_active_peppol_users(self):
        return (
            self.sudo()
            .with_context(active_test=True)
            .search(
                [
                    ('proxy_type', 'in', self._get_peppol_proxy_types()),
                    ('edi_mode', 'in', BOUND_EDI_MODES),
                ]
            )
        )

    @api.model
    def _bedoo_peppol_guard_error(self, bind_missing=True):
        """Return a message if Peppol traffic must be refused on this database, else ``False``.

        On the production server, a connection without binding (registered before bedoo_base)
        is bound once, unless ``bind_missing`` is False (read-only callers).
        """
        users = self._bedoo_active_peppol_users()
        if not users:
            return False
        prod_allowed = bedoo_config.prod_allowed()
        if not prod_allowed and 'prod' in users.mapped('edi_mode'):
            return self.env._(
                "This database holds a Peppol connection in production mode, but this server is not "
                "the production server. Peppol is blocked. Run `bedoo peppol purge-identity` to remove "
                "the copied Peppol identity."
            )
        current_uuid = self.env['ir.config_parameter'].sudo().get_str('database.uuid')
        current_instance = bedoo_config.instance_id()
        binding = self._bedoo_get_peppol_binding()
        if not binding:
            if prod_allowed and current_instance:
                if not bind_missing:
                    return False
                self._bedoo_write_peppol_binding('prod' if 'prod' in users.mapped('edi_mode') else users[:1].edi_mode)
                _logger.warning(
                    "bedoo: existing Peppol connection had no binding; bound it to instance %s", current_instance
                )
                return False
            return self.env._(
                "This database has a Peppol connection without a bedoo binding (registered before "
                "bedoo_base was installed, or copied from another server). Peppol is blocked. "
                "Run `bedoo peppol purge-identity` and register again."
            )
        # The database name catches copies on the same server (createdb -T, a raw
        # pg_restore under another name): those keep both the uuid and the instance id.
        if (
            binding.get('database_uuid') != current_uuid
            or binding.get('instance_id') != current_instance
            or binding.get('database_name', self.env.cr.dbname) != self.env.cr.dbname
        ):
            return self.env._(
                "This database is a clone of a Peppol-registered instance; its Peppol identity belongs "
                "to instance %(bound_instance)s (database %(bound_name)s, %(bound_db)s…), but this is "
                "instance %(instance)s (database %(name)s, %(db)s…). Peppol is blocked. Run "
                "`bedoo peppol purge-identity` to remove the copied identity.",
                bound_instance=binding.get('instance_id') or '-',
                bound_name=binding.get('database_name') or '-',
                bound_db=_short(binding.get('database_uuid')),
                instance=current_instance or '-',
                name=self.env.cr.dbname,
                db=_short(current_uuid),
            )
        return False

    @api.model
    def _bedoo_check_peppol_binding(self):
        if error := self._bedoo_peppol_guard_error():
            raise UserError(error)

    def _bedoo_is_peppol(self, proxy_type=None):
        return (proxy_type or self.proxy_type) in self._get_peppol_proxy_types()

    def _bedoo_raise_prod_not_allowed(self):
        raise UserError(
            self.env._(
                "bedoo: Peppol production mode is only allowed on the production server "
                "([bedoo] role = prod and peppol_mode = prod)."
            )
        )

    # -------------------------------------------------------------------------
    # Hard stops
    # -------------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        peppol_vals = [vals for vals in vals_list if self._bedoo_is_peppol(vals.get('proxy_type'))]
        if any(vals.get('edi_mode') == 'prod' for vals in peppol_vals) and not bedoo_config.prod_allowed():
            self._bedoo_raise_prod_not_allowed()
        bound = [vals for vals in peppol_vals if vals.get('edi_mode') in BOUND_EDI_MODES]
        if bound:
            self._bedoo_require_instance_id()
            self._bedoo_check_peppol_binding()
        users = super().create(vals_list)
        if bound:
            new_bound = users.filtered(lambda u: u._bedoo_is_peppol() and u.edi_mode in BOUND_EDI_MODES)
            self._bedoo_write_peppol_binding(new_bound[-1:].edi_mode)
        return users

    def write(self, vals):
        if ('edi_mode' in vals or 'proxy_type' in vals) and not bedoo_config.prod_allowed():
            for user in self:
                if (
                    self._bedoo_is_peppol(vals.get('proxy_type', user.proxy_type))
                    and vals.get('edi_mode', user.edi_mode) == 'prod'
                ):
                    self._bedoo_raise_prod_not_allowed()
        return super().write(vals)

    def _make_request(self, url, params=False, *, auth_type='hmac'):
        if not bedoo_config.prod_allowed():
            prod_url = PEPPOL_PROXY_URLS['prod']
            if url and prod_url and url.startswith(prod_url):
                self._bedoo_raise_prod_not_allowed()
            if any(user._bedoo_is_peppol() and user.edi_mode == 'prod' for user in self):
                self._bedoo_raise_prod_not_allowed()
        if any(user._bedoo_is_peppol() for user in self):
            self._bedoo_check_peppol_binding()
        return super()._make_request(url, params, auth_type=auth_type)

    # -------------------------------------------------------------------------
    # Crons: skip (never raise) when Peppol is blocked, to avoid crash loops
    # -------------------------------------------------------------------------

    def _bedoo_peppol_cron_blocked(self, cron_name):
        error = self._bedoo_peppol_guard_error()
        if error:
            _logger.error("bedoo: Peppol cron %s skipped: %s", cron_name, error)
        return bool(error)

    def _cron_peppol_get_new_documents(self):
        if self._bedoo_peppol_cron_blocked('get_new_documents'):
            return None
        return super()._cron_peppol_get_new_documents()

    def _cron_peppol_get_message_status(self):
        if self._bedoo_peppol_cron_blocked('get_message_status'):
            return None
        return super()._cron_peppol_get_message_status()

    def _cron_peppol_get_participant_status(self):
        if self._bedoo_peppol_cron_blocked('get_participant_status'):
            return None
        return super()._cron_peppol_get_participant_status()

    def _cron_peppol_webhook_keepalive(self):
        if self._bedoo_peppol_cron_blocked('webhook_keepalive'):
            return None
        return super()._cron_peppol_webhook_keepalive()

    def _cron_peppol_auto_register_services(self):
        if self._bedoo_peppol_cron_blocked('auto_register_services'):
            return None
        return super()._cron_peppol_auto_register_services()
