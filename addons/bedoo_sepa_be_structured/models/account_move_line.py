from odoo import models

from ..tools import normalize_be_structured_reference


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _prepare_payment_line_vals(self, payment_order):
        """A free communication that is a valid Belgian structured communication
        (any spelling) becomes type BBA with the bare 12 digits, but only when the
        creditor's bank account is Belgian: a foreign supplier's 12-digit invoice
        number passes mod 97 about once in 97. A wrong check digit stays free text:
        a wrong structured reference is never sent."""
        vals = super()._prepare_payment_line_vals(payment_order)
        if vals.get("communication_type") == "normal":
            bank = self.env["res.partner.bank"].browse(vals.get("partner_bank_id"))
            if (bank.sanitized_account_number or "").upper().startswith("BE"):
                digits = normalize_be_structured_reference(vals.get("communication"))
                if digits:
                    vals.update(communication_type="BBA", communication=digits)
        return vals
