from odoo import models

from odoo.addons.bedoo_invoice_xml_import.tools import ubl


class AccountEdiUbl(models.AbstractModel):
    _inherit = 'account.edi.ubl'

    def _import_ubl_invoice_add_customer_values(self, collected_values):
        """Keep a Swiss VAT number given as a bare UID: add the suffix Odoo's check requires."""
        super()._import_ubl_invoice_add_customer_values(collected_values)
        customer_values = collected_values.get('customer_values') or {}
        if customer_values.get('vat'):
            customer_values['vat'] = ubl.swiss_vat_with_suffix(customer_values['vat'])
