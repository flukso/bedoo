from odoo import api, models
from odoo.exceptions import UserError

from ..tools import bedoo_config

PEPPOL_MODE_PARAM = 'account_peppol.edi.mode'


class IrConfigParameter(models.Model):
    _inherit = 'ir.config_parameter'

    def _bedoo_check_peppol_mode_param(self, key, value):
        if key == PEPPOL_MODE_PARAM and str(value or '').strip() == 'prod' and not bedoo_config.prod_allowed():
            raise UserError(
                self.env._(
                    "bedoo: %(key)s = prod is only allowed on the production server "
                    "([bedoo] role = prod and peppol_mode = prod).",
                    key=PEPPOL_MODE_PARAM,
                )
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._bedoo_check_peppol_mode_param(vals.get('key'), vals.get('value'))
        return super().create(vals_list)

    def write(self, vals):
        if 'key' in vals or 'value' in vals:
            for param in self:
                self._bedoo_check_peppol_mode_param(vals.get('key', param.key), vals.get('value', param.value))
        return super().write(vals)
