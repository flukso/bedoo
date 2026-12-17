from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    bedoo_peppol_guard_message = fields.Char(compute='_compute_bedoo_peppol_guard_message')

    def _compute_bedoo_peppol_guard_message(self):
        message = self.env['account_edi_proxy_client.user']._bedoo_peppol_guard_error(bind_missing=False) or False
        for settings in self:
            settings.bedoo_peppol_guard_message = message
