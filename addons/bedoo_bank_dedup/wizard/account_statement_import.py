from odoo import fields, models
from odoo.exceptions import UserError

from ..models.bedoo_bank_dedup import normalize_communication, normalize_reference


class AccountStatementImport(models.TransientModel):
    _inherit = 'account.statement.import'

    bedoo_dedup_matched = fields.Integer(readonly=True)
    bedoo_dedup_notes = fields.Text(readonly=True)
    bedoo_dedup_done = fields.Boolean(readonly=True)

    # CODA: the keys the cross-source matcher compares
    def get_st_line_vals(self, line, globalisation_dict, information_dict):
        vals = super().get_st_line_vals(line, globalisation_dict, information_dict)
        vals.update(
            {
                # record 2.1: transaction_date is the value date, entry_date the booking date
                'bedoo_dedup_value_date': line.transaction_date or False,
                'bedoo_dedup_communication': normalize_communication(
                    line.communication, structured=bool(line.communication_is_structured)
                ),
                # record 2.2: the client reference, which carries the SEPA end-to-end id
                'bedoo_dedup_end_to_end': normalize_reference(line.payment_reference),
                'bedoo_dedup_bank_ref': normalize_reference(line.transaction_ref),
            }
        )
        return vals

    def import_single_statement(self, single_statement_data, result):
        return super(AccountStatementImport, self.with_context(bedoo_dedup_file_import=True)).import_single_statement(
            single_statement_data, result
        )

    def _create_bank_statements(self, stmts_vals, result):
        """Skip lines the online feed already booked, then check the CODA balances."""
        Dedup = self.env['bedoo.bank.dedup']
        controls = []
        totals = {'aliased': 0, 'matched': 0, 'review': 0, 'compared': 0}
        for st_vals in stmts_vals:
            for line_vals in st_vals['transactions']:
                line_vals['bedoo_dedup_source'] = 'file'
            journal = self.env['account.journal'].browse(st_vals.get('journal_id'))
            if not journal or not journal._bedoo_dedup_active():
                continue
            kept, skipped, stats = Dedup._filter_lines(
                journal, st_vals['transactions'], 'file', journal.bedoo_dedup_covered_until
            )
            if 'balance_start' in st_vals:
                # as the upstream filter does for lines it skips: the statement
                # keeps its real closing balance
                for line_vals in skipped:
                    st_vals['balance_start'] += float(line_vals['amount'])
            st_vals['transactions'] = kept
            for key, value in stats.items():
                totals[key] += value
            if st_vals.get('balance_end_real') is not None and st_vals.get('date'):
                controls.append((journal, fields.Date.to_date(st_vals['date']), st_vals['balance_end_real'], st_vals))
        res = super()._create_bank_statements(stmts_vals, result)
        notes = []
        message = Dedup._stats_message(totals, self.env._('the online feed (Ponto)'))
        if message:
            notes.append(message)
        for journal, on_date, closing, st_vals in controls:
            warning = journal._bedoo_dedup_control(on_date, closing, st_vals.get('name'))
            if warning:
                notes.append(warning)
        result['notifications'].extend(notes)
        self.write(
            {
                'bedoo_dedup_matched': self.bedoo_dedup_matched + totals['matched'],
                'bedoo_dedup_notes': '\n\n'.join(filter(None, [self.bedoo_dedup_notes] + notes)),
            }
        )
        return res

    def import_single_file(self, file_data, result):
        res = super().import_single_file(file_data, result)
        self.bedoo_dedup_done = True
        return res

    def _import_file(self):
        """A CODA file whose lines were all booked from the feed is a successful import.

        Upstream refuses an import that creates no statement ("already imported").
        When this import matched lines of the online feed (new aliases, a balance
        control), that work is kept and reported instead. A re-import, where
        nothing new was matched, is still refused as before.
        """
        self.ensure_one()
        try:
            return super()._import_file()
        except UserError:
            if not (self.bedoo_dedup_done and self.bedoo_dedup_matched):
                raise
            return {'statement_ids': [], 'notifications': [self.bedoo_dedup_notes]}
