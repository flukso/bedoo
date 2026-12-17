from markupsafe import Markup

from odoo import fields, models
from odoo.exceptions import UserError

from .bedoo_bank_dedup_alias import SOURCES


class AccountBankStatementLine(models.Model):
    _inherit = 'account.bank.statement.line'

    bedoo_dedup_source = fields.Selection(SOURCES, string='Import source', readonly=True, copy=False, index=True)
    bedoo_dedup_value_date = fields.Date(string='Value date', readonly=True, copy=False)
    bedoo_dedup_communication = fields.Char(string='Normalised communication', readonly=True, copy=False)
    bedoo_dedup_end_to_end = fields.Char(string='End-to-end ID', readonly=True, copy=False)
    bedoo_dedup_bank_ref = fields.Char(string='Bank reference', readonly=True, copy=False)
    bedoo_dedup_state = fields.Selection(
        [('review', 'Possible duplicate'), ('kept', 'Kept after review')],
        string='Duplicate check',
        readonly=True,
        copy=False,
        index=True,
    )
    bedoo_dedup_reason = fields.Char(string='Why in review', readonly=True, copy=False)
    bedoo_dedup_candidate_ids = fields.Many2many(
        'account.bank.statement.line',
        'bedoo_bank_dedup_candidate_rel',
        'line_id',
        'candidate_id',
        string='Possible duplicate of',
        copy=False,
    )
    bedoo_dedup_alias_ids = fields.One2many(
        'bedoo.bank.dedup.alias',
        'line_id',
        string='Duplicate import ids',
        readonly=True,
        copy=False,
    )

    def _bedoo_dedup_review_action(self):
        return self.env['ir.actions.act_window']._for_xml_id('bedoo_bank_dedup.action_bedoo_dedup_lines')

    def action_bedoo_dedup_confirm_duplicate(self):
        """The line in review is the same transaction as its single remaining candidate.

        The line is removed (cancelled where the audit trail forbids deletion) and
        its import id becomes an alias of the candidate, so importing it again skips it.
        """
        Alias = self.env['bedoo.bank.dedup.alias']
        for line in self:
            if line.bedoo_dedup_state != 'review':
                raise UserError(self.env._('Only a line in review can be confirmed as a duplicate.'))
            candidate = line.bedoo_dedup_candidate_ids.filtered(lambda c: c.state != 'cancel')
            if len(candidate) != 1:
                raise UserError(
                    self.env._(
                        'Line "%(line)s" has %(count)s candidates. Keep only the transaction it '
                        'duplicates in "Possible duplicate of", then confirm again.',
                        line=line.payment_ref or line.display_name,
                        count=len(candidate),
                    )
                )
            if line.is_reconciled or line.line_ids.matched_debit_ids or line.line_ids.matched_credit_ids:
                raise UserError(
                    self.env._(
                        'Line "%(line)s" is reconciled. Undo the reconciliation first.',
                        line=line.payment_ref or line.display_name,
                    )
                )
            import_id, source = line.unique_import_id, line.bedoo_dedup_source
            statement, amount, label = line.statement_id, line.amount, line.payment_ref
            if statement:
                # Odoo refuses to delete a line of a valid statement: take it out
                # first, and keep the statement consistent with its real closing
                # balance, as the upstream import does for the lines it skips.
                line.statement_id = False
                statement.balance_start += amount
            line.unlink()
            if import_id:
                Alias.create({'line_id': candidate.id, 'unique_import_id': import_id, 'source': source})
            candidate.move_id.message_post(
                body=Markup('<p>%s</p>')
                % self.env._(
                    'Confirmed as the same transaction as imported line "%(label)s" (%(import_id)s), '
                    'which was removed.',
                    label=label or '',
                    import_id=import_id or '-',
                )
            )
        return self._bedoo_dedup_review_action()

    def action_bedoo_dedup_keep(self):
        """The line in review is a transaction of its own: keep it."""
        for line in self.filtered(lambda line: line.bedoo_dedup_state == 'review'):
            line.write({'bedoo_dedup_state': 'kept', 'bedoo_dedup_candidate_ids': [fields.Command.clear()]})
            line.move_id.message_post(
                body=Markup('<p>%s</p>') % self.env._('Kept after review: not a duplicate of another bank line.')
            )
        return True
