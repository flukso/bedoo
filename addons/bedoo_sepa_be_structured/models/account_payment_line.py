from odoo import api, fields, models
from odoo.exceptions import ValidationError

from ..tools import normalize_be_structured_reference


class AccountPaymentLine(models.Model):
    _inherit = "account.payment.line"

    # account_banking_pain_base writes the selection key verbatim as
    # RmtInf/Strd/CdtrRefInf/Tp/Issr (like its own "ISO" key), hence "BBA".
    # Non-"normal" lines are never grouped upstream (payment_line_hashcode).
    communication_type = fields.Selection(
        selection_add=[("BBA", "Belgian structured (BBA)")],
        ondelete={"BBA": "set default"},
    )

    @api.model
    def _bba_normalize_vals(self, vals, communication_type, communication):
        """Return vals with a BBA communication reduced to its 12 digits, when valid.
        An invalid one is left as is, for the constraint to reject."""
        if communication_type == "BBA":
            digits = normalize_be_structured_reference(communication)
            if digits and digits != communication:
                return {**vals, "communication": digits}
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [
            self._bba_normalize_vals(vals, vals.get("communication_type"), vals.get("communication"))
            for vals in vals_list
        ]
        return super().create(vals_list)

    def write(self, vals):
        if "communication" not in vals and vals.get("communication_type") != "BBA":
            return super().write(vals)
        bba_lines = self.filtered(lambda line: vals.get("communication_type", line.communication_type) == "BBA")
        for line in bba_lines:
            line_vals = self._bba_normalize_vals(vals, "BBA", vals.get("communication", line.communication))
            super(AccountPaymentLine, line).write(line_vals)
        others = self - bba_lines
        if others:
            super(AccountPaymentLine, others).write(vals)
        return True

    @api.onchange("communication", "communication_type")
    def _onchange_bba_communication(self):
        if self.communication_type == "BBA":
            digits = normalize_be_structured_reference(self.communication)
            if digits:
                self.communication = digits

    @api.constrains("communication", "communication_type")
    def _check_bba_communication(self):
        for line in self:
            if line.communication_type != "BBA":
                continue
            if not line.communication or (normalize_be_structured_reference(line.communication) != line.communication):
                raise ValidationError(
                    self.env._(
                        "Payment line %(line)s: '%(comm)s' is not a valid Belgian "
                        "structured communication (+++123/4567/89012+++, the last two "
                        "digits are the first ten modulo 97).",
                        line=line.name,
                        comm=line.communication or "",
                    )
                )
