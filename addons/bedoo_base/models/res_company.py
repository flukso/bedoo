from odoo import fields, models

from ..tools import bedoo_config


class ResCompany(models.Model):
    _inherit = 'res.company'

    # account_payment_mode (OCA) empties the company bank account on every customer
    # invoice without a payment mode unless this is set, so invoices went out without
    # the IBAN to pay to: not on the PDF, no PayeeFinancialAccount in the Peppol UBL.
    # bedoo keeps Odoo's own choice of bank account by default (still switchable in
    # Settings); existing companies get it on install and on the 20.0.0.3.0 upgrade.
    keep_partner_bank_without_payment_mode = fields.Boolean(default=True)

    def _get_peppol_edi_mode(self, temporary_eas=False):
        # Odoo falls back to 'prod' when nothing is configured; bedoo never does
        # unless this is the production server. An existing prod proxy user on a
        # non-prod server is downgraded here too; the hard stops in
        # account_edi_proxy_client.user and PeppolIAPConnector refuse its traffic.
        mode = super()._get_peppol_edi_mode(temporary_eas=temporary_eas)
        if mode == 'prod' and not bedoo_config.prod_allowed():
            return bedoo_config.nonprod_peppol_mode()
        return mode
