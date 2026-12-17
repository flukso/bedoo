"""Bank flow on bedoo's stack: reconciliation, CODA import and the Ponto feed.

Each class runs in its own company with the Belgian ``be_comp`` chart, so the
tests do not depend on the data of the database (fresh or demo). Dates are
fixed, bank account numbers are synthetic (checksum-valid) except the one the
CODA sample file of account_statement_import_coda carries, and no network is
reached: the Ponto HTTP layer is replaced by a fake server.
"""

import base64
import json
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged
from odoo.tools.misc import file_open

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

# synthetic Belgian IBANs (valid check digits, no real account behind them)
IBAN_PONTO = 'BE43000000000101'
IBAN_COUNTERPART_1 = 'BE32000000000202'
IBAN_COUNTERPART_2 = 'BE21000000000303'
# the account of account_statement_import_coda's own sample file
CODA_SAMPLE = 'account_statement_import_coda/test_coda_file/Ontvangen_CODA.2012-01-11-18.59.15.txt'
CODA_SAMPLE_IBAN = 'BE46737018594236'

PONTO_MODULE = 'odoo.addons.account_statement_import_online_ponto.models.ponto_interface'


class BankFlowCase(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    @AccountTestInvoicingCommon.setup_chart_template('be_comp')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.bank_journal = cls.company_data['default_journal_bank']
        cls.StatementLine = cls.env['account.bank.statement.line']

    @classmethod
    def _company_bank_account(cls, number):
        return cls.env['res.partner.bank'].create(
            {
                'account_number': number,
                'partner_id': cls.company.partner_id.id,
                'company_id': cls.company.id,
            }
        )

    def _post_invoice(self, amount, ref_date='2025-03-03'):
        invoice = self.env['account.move'].create(
            {
                'move_type': 'out_invoice',
                'partner_id': self.partner_a.id,
                'invoice_date': ref_date,
                'date': ref_date,
                'invoice_line_ids': [
                    Command.create(
                        {
                            'name': 'service',
                            'quantity': 1,
                            'price_unit': amount,
                            'account_id': self.company_data['default_account_revenue'].id,
                            'tax_ids': [Command.clear()],
                        }
                    )
                ],
            }
        )
        invoice.action_post()
        return invoice


@tagged('post_install', '-at_install', 'bedoo')
class TestBankReconcile(BankFlowCase):
    """account_reconcile_oca on the be_comp chart."""

    @staticmethod
    def _receivable(invoice):
        return invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')

    def _statement_line(self, amount, payment_ref, partner=None, auto=False):
        # account_reconcile_oca only auto-reconciles new lines in test mode
        # when this context key is set
        model = self.StatementLine.with_context(_test_account_reconcile_oca=auto)
        return model.create(
            {
                'journal_id': self.bank_journal.id,
                'date': '2025-03-10',
                'amount': amount,
                'payment_ref': payment_ref,
                'partner_id': partner.id if partner else False,
            }
        )

    def _set_manual_counterpart(self, line, move_line):
        """Add move_line to the reconcile widget and select it, as a user does."""
        with Form(line, view='account_reconcile_oca.bank_statement_line_form_reconcile_view') as form:
            form.add_account_move_line_id = move_line
        # clicking the line in the widget sets the (invisible) manual_reference
        # field, which runs its onchange
        line.manual_reference = f'account.move.line;{move_line.id}'
        line._onchange_manual_reconcile_reference()
        self.assertEqual(line.reconcile_data_info['manual_reference'], line.manual_reference)

    def test_auto_reconcile_and_unreconcile(self):
        """Catches: a bank line whose reference and partner match an open
        customer invoice is no longer reconciled on create, or unreconcile
        no longer reopens the invoice."""
        invoice = self._post_invoice(100.0)
        line = self._statement_line(100.0, invoice.name, partner=self.partner_a, auto=True)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(invoice.payment_state, 'paid')

        line.unreconcile_bank_line()
        self.assertFalse(line.is_reconciled)
        self.assertEqual(invoice.payment_state, 'not_paid')
        self.assertAlmostEqual(invoice.amount_residual, 100.0)

    def test_partial_line_full_paid_leaves_open_balance(self):
        """Catches: "full paid" on a partial payment (200 on a 250 invoice) no
        longer pays the invoice in full and books the 50 difference as a new
        open receivable of the partner."""
        invoice = self._post_invoice(250.0)
        line = self._statement_line(200.0, 'unrelated text')
        self.assertFalse(line.is_reconciled)
        receivable = self._receivable(invoice)

        self._set_manual_counterpart(line, receivable)
        self.assertEqual(
            sorted((d['kind'], d['amount']) for d in line.reconcile_data_info['data']),
            [('liquidity', 200.0), ('other', -200.0)],
        )
        line.button_manual_reference_full_paid()
        self.assertEqual(
            sorted((d['kind'], d['amount']) for d in line.reconcile_data_info['data']),
            [('liquidity', 200.0), ('other', -250.0), ('other', 50.0)],
        )
        self.assertTrue(line.can_reconcile)
        line.reconcile_bank_line()

        self.assertTrue(line.is_reconciled)
        self.assertEqual(invoice.payment_state, 'paid')
        self.assertAlmostEqual(invoice.amount_residual, 0.0)
        open_item = line.move_id.line_ids.filtered(lambda aml: aml.account_id == receivable.account_id and aml.debit)
        self.assertEqual(len(open_item), 1)
        self.assertAlmostEqual(open_item.debit, 50.0)
        self.assertAlmostEqual(open_item.amount_residual, 50.0)
        self.assertEqual(open_item.partner_id, self.partner_a)

    def test_full_paid_on_line_at_original_amount(self):
        """Catches the KeyError 'original_amount_unsigned' of "full paid" on a
        counterpart taken at its full amount (OCA/account-reconcile#1080,
        forward-ported to our 20.0 fork)."""
        invoice = self._post_invoice(250.0)
        line = self._statement_line(250.0, 'unrelated text')
        self._set_manual_counterpart(line, self._receivable(invoice))
        counterpart = [d for d in line.reconcile_data_info['data'] if d.get('id') == self._receivable(invoice).id]
        self.assertEqual(counterpart[0]['amount'], -250.0)
        self.assertNotIn('original_amount_unsigned', counterpart[0])

        line.button_manual_reference_full_paid()  # raised KeyError before the fix
        line.reconcile_bank_line()
        self.assertTrue(line.is_reconciled)
        self.assertEqual(invoice.payment_state, 'paid')

    def test_open_statement_lines_uses_statement_journal(self):
        """Catches: "Open Statement Lines" on a statement proposing the
        statement id instead of its journal as default journal for new lines
        (our fork's fix 1c651ebb). The ids of the second bank journal and of
        the statement are made to differ, so a regression cannot pass by
        coincidence."""
        journal = self.bank_journal.copy({'name': 'Bank 2', 'code': 'BNK2T'})

        def new_statement(name):
            return self.env['account.bank.statement'].create(
                {
                    'name': name,
                    'journal_id': journal.id,
                    'line_ids': [
                        Command.create(
                            {
                                'journal_id': journal.id,
                                'date': '2025-03-10',
                                'amount': 10.0,
                                'payment_ref': name,
                            }
                        )
                    ],
                }
            )

        statement = new_statement('ST 2025/03')
        if statement.id == journal.id:
            statement = new_statement('ST 2025/03 bis')
        action = statement.with_context(
            active_model='account.bank.statement', active_id=statement.id
        ).action_open_statement_lines()
        self.assertEqual(action['context']['default_journal_id'], journal.id)
        self.assertIn(('statement_id', '=', statement.id), action['domain'])


@tagged('post_install', '-at_install', 'bedoo')
class TestBankCodaImport(BankFlowCase):
    """account_statement_import_coda through the import wizard."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.coda_journal = cls.env['account.journal'].create(
            {
                'name': 'Bank CODA',
                'code': 'BCODA',
                'type': 'bank',
                'bank_account_id': cls._company_bank_account(CODA_SAMPLE_IBAN).id,
                'company_id': cls.company.id,
            }
        )
        with file_open(CODA_SAMPLE, 'rb') as coda:
            cls.coda_file = base64.b64encode(coda.read()).decode()

    def _import(self):
        wizard = self.env['account.statement.import'].create(
            {'statement_file': self.coda_file, 'statement_filename': 'sample.coda'}
        )
        return wizard.import_file_button()

    def _lines(self):
        return self.StatementLine.search([('journal_id', '=', self.coda_journal.id)])

    def test_import_then_reimport_is_refused(self):
        """Catches: the CODA import no longer lands in the journal of the
        file's account with the expected statement and amounts, or importing
        the same file twice books its lines twice (dedup on unique_import_id)."""
        self._import()
        statement = self.env['account.bank.statement'].search([('journal_id', '=', self.coda_journal.id)])
        self.assertEqual(len(statement), 1)
        self.assertEqual(statement.name, '2012/135')
        self.assertAlmostEqual(statement.balance_start, 11812.70)
        self.assertAlmostEqual(statement.balance_end_real, 13646.05)
        lines = self._lines()
        self.assertEqual(lines, statement.line_ids)
        self.assertEqual(len(lines), 7)
        self.assertAlmostEqual(sum(lines.mapped('amount')), 1715.11)
        self.assertEqual(len(set(lines.mapped('unique_import_id'))), 7)
        for line in lines:
            self.assertTrue(line.unique_import_id.startswith(f'{CODA_SAMPLE_IBAN}-{self.coda_journal.id}-'))

        with self.assertRaisesRegex(UserError, 'already imported'):
            self._import()
        self.assertEqual(self._lines(), lines)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self.text = json.dumps(payload)


class FakePonto:
    """The Ponto Connect API as far as the module uses it, without network."""

    account_id = '00000000-0000-4000-8000-0000000000a1'

    def __init__(self, transactions):
        self.transactions = transactions
        self.calls = []

    def post(self, url, params=None, headers=None, timeout=None):
        self.calls.append(('POST', url))
        assert url.endswith('/oauth2/token'), url
        return FakeResponse({'access_token': 'test-token', 'expires_in': 1800})

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(('GET', url))
        params = params or {}
        if url.endswith('/accounts'):
            return FakeResponse({'data': [{'id': self.account_id, 'attributes': {'reference': IBAN_PONTO}}]})
        assert url.endswith(f'/accounts/{self.account_id}/transactions'), url
        # one page: a request for the page after the last transaction is empty
        return FakeResponse({'data': [] if params.get('after') else self.transactions})


def ponto_transaction(uid, date, amount, counterpart_iban, communication):
    return {
        'type': 'transaction',
        'id': uid,
        'attributes': {
            'valueDate': f'{date}T00:00:00.000Z',
            'executionDate': f'{date}T09:00:00.000Z',
            'remittanceInformationType': 'unstructured',
            'remittanceInformation': communication,
            'description': 'Wire transfer',
            'currency': 'EUR',
            'counterpartReference': counterpart_iban,
            'counterpartName': 'Counterpart',
            'amount': amount,
        },
    }


# Ponto lists transactions newest first
PONTO_TRANSACTIONS = [
    ponto_transaction('00000000-0000-4000-8000-0000000000b3', '2025-03-12', -42.10, IBAN_COUNTERPART_2, 'supplier'),
    ponto_transaction('00000000-0000-4000-8000-0000000000b2', '2025-03-11', 250.00, IBAN_COUNTERPART_1, 'invoice 2'),
    ponto_transaction('00000000-0000-4000-8000-0000000000b1', '2025-03-10', 100.00, IBAN_COUNTERPART_1, 'invoice 1'),
]


@tagged('post_install', '-at_install', 'bedoo')
class TestBankPontoFeed(BankFlowCase):
    """account_statement_import_online_ponto with a fake Ponto server."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ponto_journal = cls.env['account.journal'].create(
            {
                'name': 'Bank Ponto',
                'code': 'BPNT',
                'type': 'bank',
                'bank_account_id': cls._company_bank_account(IBAN_PONTO).id,
                'company_id': cls.company.id,
            }
        )

    def _enable_ponto(self):
        self.ponto_journal.write({'bank_statements_source': 'online', 'online_bank_statement_provider': 'ponto'})
        provider = self.ponto_journal.online_bank_statement_provider_id
        provider.write(
            {
                'username': 'test-client-id',
                'password': 'test-client-secret',
                'statement_creation_mode': 'monthly',
                'tz': 'UTC',
            }
        )
        return provider

    def _pull(self, provider, fake):
        wizard = (
            self.env['online.bank.statement.pull.wizard']
            .with_context(active_model='account.journal', active_id=self.ponto_journal.id)
            .create(
                {
                    'date_since': fields.Datetime.to_datetime('2025-03-01 00:00:00'),
                    'date_until': fields.Datetime.to_datetime('2025-03-31 23:59:59'),
                }
            )
        )
        with patch(f'{PONTO_MODULE}.requests', fake):
            wizard.action_pull()

    def _lines(self):
        return self.StatementLine.search([('journal_id', '=', self.ponto_journal.id)], order='date, id')

    def test_journal_gets_ponto_provider(self):
        """Catches: switching a bank journal to the online source with the
        Ponto service no longer creates and links a Ponto provider."""
        provider = self._enable_ponto()
        self.assertTrue(provider)
        self.assertEqual(provider.service, 'ponto')
        self.assertEqual(provider.journal_id, self.ponto_journal)
        self.assertEqual(provider.account_number, IBAN_PONTO)

    def test_pull_creates_lines_once(self):
        """Catches: a Ponto pull no longer turns the transactions of the
        account into statement lines, or a second pull of the same
        transactions books them again (dedup on the Ponto transaction id)."""
        provider = self._enable_ponto()
        fake = FakePonto(PONTO_TRANSACTIONS)
        self._pull(provider, fake)
        self.assertIn(('POST', 'https://api.myponto.com/oauth2/token'), fake.calls)

        lines = self._lines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines.mapped('amount'), [100.0, 250.0, -42.10])
        self.assertEqual([str(d) for d in lines.mapped('date')], ['2025-03-10', '2025-03-11', '2025-03-12'])
        self.assertEqual(len(lines.statement_id), 1)
        self.assertAlmostEqual(lines.statement_id.balance_end, 307.90)
        for line, txn in zip(lines, reversed(PONTO_TRANSACTIONS), strict=True):
            self.assertIn(txn['id'], line.unique_import_id)
            self.assertEqual(line.account_number, txn['attributes']['counterpartReference'])

        self._pull(provider, FakePonto(PONTO_TRANSACTIONS))
        self.assertEqual(self._lines(), lines)
