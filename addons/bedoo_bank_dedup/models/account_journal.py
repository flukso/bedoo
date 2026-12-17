from markupsafe import Markup

from odoo import fields, models


class AccountJournal(models.Model):
    _inherit = 'account.journal'

    bedoo_dedup_primary_feed = fields.Selection(
        [('none', 'None'), ('ponto', 'Ponto')],
        string='Primary feed',
        default='none',
        required=True,
        help='With Ponto as primary feed, a CODA import compares the lines Ponto already '
        'covers with the booked Ponto lines instead of booking them again, and a Ponto pull '
        'skips transactions a CODA import already booked. None: imports behave as without '
        'this module.',
    )
    bedoo_dedup_covered_until = fields.Date(
        string='Covered by the feed until',
        readonly=True,
        copy=False,
        help='Last day up to which a successful Ponto pull delivered the transactions. '
        'Set by the pulls only, never moved back. CODA lines up to this day are compared, '
        'later ones are imported normally.',
    )
    bedoo_dedup_date_tolerance = fields.Integer(
        string='Date tolerance (days)',
        default=2,
        help='Booking or value dates of both sources may differ this many days.',
    )
    bedoo_dedup_match_iban = fields.Boolean(
        string='Match counterparty account',
        default=True,
        help='When both sources carry the counterparty account, it must be the same '
        '(a different account means another transaction).',
    )
    bedoo_dedup_match_communication = fields.Boolean(
        string='Match communication',
        default=True,
        help='Compare the normalised communication; a Belgian structured reference is compared on its 12 digits.',
    )
    bedoo_dedup_match_end_to_end = fields.Boolean(
        string='Match end-to-end ID',
        default=True,
    )
    bedoo_dedup_match_bank_ref = fields.Boolean(
        string='Match bank reference',
        default=False,
        help="Compare CODA's bank reference with Ponto's internalReference. Off by "
        'default: whether a bank fills both with the same value is to be verified per bank.',
    )
    bedoo_dedup_accept_weak = fields.Boolean(
        string='Accept amount and date alone',
        default=False,
        help='Treat a single candidate that matches on amount and date, with no other key '
        'to compare, as the same transaction. Off: such lines go to review.',
    )
    bedoo_dedup_control_date = fields.Date(string='Last CODA control date', readonly=True, copy=False)
    bedoo_dedup_control_balance = fields.Monetary(
        string='CODA closing balance',
        currency_field='bedoo_dedup_currency_id',
        readonly=True,
        copy=False,
    )
    bedoo_dedup_control_gap = fields.Monetary(
        string='Gap with the books',
        currency_field='bedoo_dedup_currency_id',
        readonly=True,
        copy=False,
        help='CODA closing balance minus the balance of the bank account in the books on that date.',
    )
    bedoo_dedup_currency_id = fields.Many2one('res.currency', compute='_compute_bedoo_dedup_currency_id')

    def _compute_bedoo_dedup_currency_id(self):
        for journal in self:
            journal.bedoo_dedup_currency_id = journal.currency_id or journal.company_id.currency_id

    def _bedoo_dedup_active(self):
        self.ensure_one()
        return self.type == 'bank' and self.bedoo_dedup_primary_feed == 'ponto'

    def _bedoo_dedup_extend_coverage(self, covered_until):
        """Move the covered-until date forward, never back."""
        for journal in self.sudo():
            if not journal.bedoo_dedup_covered_until or covered_until > journal.bedoo_dedup_covered_until:
                journal.bedoo_dedup_covered_until = covered_until

    def _bedoo_dedup_book_balance(self, on_date):
        """Balance of the journal's bank account in the books at the end of on_date."""
        self.ensure_one()
        company_currency = self.company_id.currency_id
        currency = self.currency_id or company_currency
        field_name = 'balance' if currency == company_currency else 'amount_currency'
        [(total,)] = (
            self.env['account.move.line']
            .sudo()
            ._read_group(
                [
                    ('account_id', '=', self.default_account_id.id),
                    ('company_id', '=', self.company_id.id),
                    ('parent_state', '=', 'posted'),
                    ('date', '<=', on_date),
                ],
                aggregates=[f'{field_name}:sum'],
            )
        )
        return total or 0.0

    def _bedoo_dedup_control(self, on_date, closing_balance, statement_name):
        """Compare a CODA closing balance with the books; log it and return a warning or False."""
        self.ensure_one()
        currency = self.currency_id or self.company_id.currency_id
        book_balance = self._bedoo_dedup_book_balance(on_date)
        gap = currency.round(closing_balance - book_balance)
        self.sudo().write(
            {
                'bedoo_dedup_control_date': on_date,
                'bedoo_dedup_control_balance': closing_balance,
                'bedoo_dedup_control_gap': gap,
            }
        )
        values = {
            'statement': statement_name or '-',
            'date': fields.Date.to_string(on_date),
            'closing': currency.format(closing_balance),
            'books': currency.format(book_balance),
            'gap': currency.format(gap),
        }
        if currency.is_zero(gap):
            body = self.env._(
                'CODA control %(statement)s: the closing balance %(closing)s on %(date)s matches the books.',
                **values,
            )
            warning = False
        else:
            body = self.env._(
                'CODA control %(statement)s: the closing balance on %(date)s is %(closing)s, the books '
                'show %(books)s. Gap: %(gap)s. Check for missing or double-booked transactions.',
                **values,
            )
            warning = body
        self.sudo().message_post(body=Markup('<p>%s</p>') % body)
        return warning

    def write(self, vals):
        # The file import sets the journal's source to "file import", which makes
        # account_statement_import_online unlink the journal from its provider. For a
        # journal with Ponto as primary feed, CODA is the fallback: keep the feed.
        if (
            self.env.context.get('bedoo_dedup_file_import')
            and vals.get('bank_statements_source') == 'file_import_oca'
            and self
            and all(journal._bedoo_dedup_active() and journal.bank_statements_source == 'online' for journal in self)
        ):
            vals = {key: value for key, value in vals.items() if key != 'bank_statements_source'}
            if not vals:
                return True
        return super().write(vals)
