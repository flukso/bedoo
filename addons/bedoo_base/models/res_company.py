from odoo import models

from ..tools import bedoo_config


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _get_peppol_edi_mode(self, temporary_eas=False):
        # Odoo falls back to 'prod' when nothing is configured; bedoo never does
        # unless this is the production server. An existing prod proxy user on a
        # non-prod server is downgraded here too; the hard stops in
        # account_edi_proxy_client.user and PeppolIAPConnector refuse its traffic.
        mode = super()._get_peppol_edi_mode(temporary_eas=temporary_eas)
        if mode == 'prod' and not bedoo_config.prod_allowed():
            return bedoo_config.nonprod_peppol_mode()
        return mode
