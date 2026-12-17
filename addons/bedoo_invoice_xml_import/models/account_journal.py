from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class AccountJournal(models.Model):
    _inherit = 'account.journal'

    keep_original_number = fields.Boolean(
        string="Keep original document numbers",
        help="Sales journal for invoices issued by another system and imported from UBL files: "
        "the entries keep the number of the original document instead of a number from this "
        "journal's sequence. Never use it for the journal you invoice from.",
    )

    @api.constrains('keep_original_number', 'type')
    def _check_keep_original_number(self):
        for journal in self:
            if journal.keep_original_number and journal.type != 'sale':
                raise ValidationError(_("Only a sales journal can keep original document numbers."))
