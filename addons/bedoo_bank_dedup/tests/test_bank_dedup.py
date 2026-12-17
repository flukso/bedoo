"""Cross-source duplicate filtering between the Ponto feed and CODA imports.

Each class runs in its own company with the Belgian ``be_comp`` chart. Dates
are fixed, IBANs are synthetic (checksum-valid), the CODA files are built here
from a fixed-width template, and no network is reached: the Ponto HTTP layer is
replaced by a fake server.
"""

import base64
import json
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.bedoo_bank_dedup.models.bedoo_bank_dedup import normalize_communication, normalize_reference

# synthetic Belgian IBANs (valid check digits, no real account behind them)
IBAN_OWN = 'BE28000000050520'
IBAN_CP1 = 'BE81000000060624'
IBAN_CP2 = 'BE37000000070728'
IBAN_CP3 = 'BE90000000080832'

PONTO_MODULE = 'odoo.addons.account_statement_import_online_ponto.models.ponto_interface'


def ogm(first_ten):
    """A valid Belgian structured reference as 12 digits."""
    return f'{first_ten}{(int(first_ten) % 97 or 97):02d}'


OGM_1 = ogm('0101234567')


# --------------------------------------------------------------------------- CODA


def _ddmmyy(date_str):
    year, month, day = date_str.split('-')
    return f'{day}{month}{year[2:]}'


def _amount(value):
    return f'{round(abs(value) * 1000):015d}'


def _sign(value):
    return '1' if value < 0 else '0'


def _record(parts):
    """A 128-character CODA record from {position: text}."""
    chars = [' '] * 128
    for pos, text in parts.items():
        chars[pos : pos + len(text)] = text
    assert len(chars) == 128, parts
    return ''.join(chars)


def coda_movement(ref, entry_date, amount, counterpart_iban, communication, value_date=None, e2e='', bank_ref=None):
    return {
        'ref': ref,
        'entry_date': entry_date,
        'value_date': value_date or entry_date,
        'amount': amount,
        'iban': counterpart_iban,
        'communication': communication,
        'e2e': e2e,
        'bank_ref': bank_ref or f'BREF{ref:017d}',
    }


def coda_file(old_balance, old_date, new_balance, new_date, movements, seq='001'):
    """A CODA v2 file for IBAN_OWN with records 0, 1, 2.1-2.3, 8 and 9."""
    records = [
        _record({0: '00000', 5: _ddmmyy(new_date), 11: '000', 14: '05', 127: '2'}),
        _record(
            {
                0: '12',
                2: seq,
                5: IBAN_OWN,
                39: 'EUR',
                42: _sign(old_balance),
                43: _amount(old_balance),
                58: _ddmmyy(old_date),
                64: 'EXAMPLE BV',
                90: 'Current account',
                125: seq,
            }
        ),
    ]
    for mv in movements:
        ref_move = f'{mv["ref"]:04d}'
        comm = mv['communication']
        movement = {
            0: '21',
            2: ref_move,
            6: '0000',
            10: mv['bank_ref'][:21],
            31: _sign(mv['amount']),
            32: _amount(mv['amount']),
            47: _ddmmyy(mv['value_date']),
            53: '0',
            54: '01',
            56: '50',
            58: '000',
            115: _ddmmyy(mv['entry_date']),
            121: seq,
            124: '0',
            125: '1',
            127: '0',
        }
        if comm.isdigit() and len(comm) == 12:
            movement.update({61: '1', 62: '101', 65: comm})
        else:
            movement.update({61: '0', 62: comm[:53]})
        records.append(_record(movement))
        records.append(_record({0: '22', 2: ref_move, 6: '0000', 63: mv['e2e'][:35], 125: '1'}))
        records.append(_record({0: '23', 2: ref_move, 6: '0000', 10: mv['iban'], 44: 'EUR', 47: 'Counterpart'}))
    records.append(
        _record({0: '8', 1: seq, 4: IBAN_OWN, 41: _sign(new_balance), 42: _amount(new_balance), 57: _ddmmyy(new_date)})
    )
    records.append(_record({0: '9'}))
    return '\n'.join(records) + '\n'


# --------------------------------------------------------------------------- Ponto


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self.text = json.dumps(payload)


class FakePonto:
    """The Ponto Connect API as far as the module uses it, without network."""

    account_id = '00000000-0000-4000-8000-0000000000a1'

    def __init__(self, transactions, fail=False):
        self.transactions = transactions
        self.fail = fail

    def post(self, url, params=None, headers=None, timeout=None):
        assert url.endswith('/oauth2/token'), url
        return FakeResponse({'access_token': 'test-token', 'expires_in': 1800})

    def get(self, url, params=None, headers=None, timeout=None):
        params = params or {}
        if url.endswith('/accounts'):
            return FakeResponse({'data': [{'id': self.account_id, 'attributes': {'reference': IBAN_OWN}}]})
        assert url.endswith(f'/accounts/{self.account_id}/transactions'), url
        if self.fail:
            return FakeResponse({'errors': [{'code': 'serverError'}]}, status_code=500)
        return FakeResponse({'data': [] if params.get('after') else self.transactions})


def ponto_txn(uid, date, amount, counterpart_iban, communication, structured=False, e2e=None, value_date=None):
    attributes = {
        'valueDate': f'{value_date or date}T00:00:00.000Z',
        'executionDate': f'{date}T09:00:00.000Z',
        'remittanceInformationType': 'structured' if structured else 'unstructured',
        'remittanceInformation': communication,
        'description': 'Transfer',
        'currency': 'EUR',
        'counterpartReference': counterpart_iban,
        'counterpartName': 'Counterpart',
        'amount': amount,
    }
    if e2e:
        attributes['endToEndId'] = e2e
    return {'type': 'transaction', 'id': f'00000000-0000-4000-8000-{uid:012d}', 'attributes': attributes}


# the same three bank transactions, as each source reports them
P1 = ponto_txn(1, '2025-03-10', 100.00, IBAN_CP1, OGM_1, structured=True)
P2 = ponto_txn(2, '2025-03-11', 250.00, IBAN_CP2, 'Invoice 2025/0002', e2e='E2E-0002')
P3 = ponto_txn(3, '2025-03-12', -42.10, IBAN_CP3, 'Supplier ref 77', e2e='NOTPROVIDED')
# CODA books P1 and P3 a day later than Ponto executes them
C1 = coda_movement(1, '2025-03-11', 100.00, IBAN_CP1, OGM_1, value_date='2025-03-10')
C2 = coda_movement(2, '2025-03-11', 250.00, IBAN_CP2, 'INVOICE 2025/0002', e2e='E2E-0002')
C3 = coda_movement(3, '2025-03-13', -42.10, IBAN_CP3, 'Supplier ref 77')
TOTAL_123 = 307.90


@tagged('post_install', '-at_install', 'bedoo')
class TestBankDedup(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    @AccountTestInvoicingCommon.setup_chart_template('be_comp')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.Line = cls.env['account.bank.statement.line']
        cls.Alias = cls.env['bedoo.bank.dedup.alias']
        bank_account = cls.env['res.partner.bank'].create(
            {'account_number': IBAN_OWN, 'partner_id': cls.company.partner_id.id, 'company_id': cls.company.id}
        )
        cls.journal = cls.env['account.journal'].create(
            {
                'name': 'Bank Feed',
                'code': 'BFEED',
                'type': 'bank',
                'bank_account_id': bank_account.id,
                'company_id': cls.company.id,
            }
        )
        cls.journal.write({'bank_statements_source': 'online', 'online_bank_statement_provider': 'ponto'})
        cls.provider = cls.journal.online_bank_statement_provider_id
        cls.provider.write(
            {
                'username': 'test-client-id',
                'password': 'test-client-secret',
                'statement_creation_mode': 'monthly',
                'tz': 'UTC',
            }
        )
        cls.journal.bedoo_dedup_primary_feed = 'ponto'

    # helpers ---------------------------------------------------------------

    def _pull(self, transactions, until='2025-03-31 23:59:59', since='2025-03-01 00:00:00', fail=False):
        wizard = (
            self.env['online.bank.statement.pull.wizard']
            .with_context(active_model='account.journal', active_id=self.journal.id)
            .create(
                {
                    'date_since': fields.Datetime.to_datetime(since),
                    'date_until': fields.Datetime.to_datetime(until),
                }
            )
        )
        with patch(f'{PONTO_MODULE}.requests', FakePonto(transactions, fail=fail)):
            wizard.action_pull()

    def _import(self, content):
        wizard = self.env['account.statement.import'].create(
            {
                'statement_file': base64.b64encode(content.encode('cp1252')).decode(),
                'statement_filename': 'test.coda',
            }
        )
        action = wizard.import_file_button()
        return action.get('params', {}).get('message', '')

    def _lines(self, **filters):
        domain = [('journal_id', '=', self.journal.id)]
        domain += [(key, '=', value) for key, value in filters.items()]
        return self.Line.search(domain, order='date, id')

    def _coda_123(self, closing=TOTAL_123, opening=0.0):
        return coda_file(opening, '2025-03-09', closing, '2025-03-13', [C1, C2, C3])

    # tests -----------------------------------------------------------------

    def test_overlap_books_nothing_twice_and_balance_matches(self):
        """Catches: a CODA file covering transactions Ponto already booked
        books them a second time, the CODA ids are not stored as aliases on the
        Ponto lines, the CODA control reports a gap although the books match,
        the fully matched import is refused as "already imported", or the CODA
        import unlinks the journal from its Ponto provider."""
        self._pull([P3, P2, P1])
        ponto_lines = self._lines()
        self.assertEqual(len(ponto_lines), 3)
        self.assertEqual(self.journal.bedoo_dedup_covered_until, fields.Date.to_date('2025-03-31'))

        message = self._import(self._coda_123())

        self.assertEqual(self._lines(), ponto_lines, 'no CODA line may be booked')
        self.assertEqual(self._lines(bedoo_dedup_source='file'), self.Line)
        aliases = self.Alias.search([('journal_id', '=', self.journal.id)])
        self.assertEqual(len(aliases), 3)
        self.assertEqual(set(aliases.mapped('source')), {'file'})
        self.assertEqual(aliases.line_id, ponto_lines)
        for alias in aliases:
            self.assertTrue(alias.unique_import_id.startswith(f'{IBAN_OWN}-{self.journal.id}-001-2025-03-09'))
        self.assertIn('3 transaction(s) were already booked', message)
        self.assertNotIn('Gap', message)
        self.assertEqual(self.journal.bedoo_dedup_control_date, fields.Date.to_date('2025-03-13'))
        self.assertAlmostEqual(self.journal.bedoo_dedup_control_balance, TOTAL_123)
        self.assertAlmostEqual(self.journal.bedoo_dedup_control_gap, 0.0)
        self.assertEqual(self.journal.bank_statements_source, 'online')
        self.assertEqual(self.journal.online_bank_statement_provider_id, self.provider)

    def test_reimport_of_coda_books_nothing(self):
        """Catches: importing the same CODA file again after its lines were
        matched to Ponto lines books them, because the aliases are not
        consulted (the CODA ids are not on any statement line)."""
        self._pull([P3, P2, P1])
        self._import(self._coda_123())
        lines = self._lines()
        with self.assertRaisesRegex(UserError, 'already imported'):
            self._import(self._coda_123())
        self.assertEqual(self._lines(), lines)

    def test_ponto_gap_filled_by_coda(self):
        """Catches: when Ponto missed a transaction, the CODA import does not
        book exactly the missing one, or the CODA statement it creates does
        not keep the bank's closing balance."""
        self._pull([P3, P1])  # P2 never came through Ponto
        message = self._import(self._coda_123())

        coda_lines = self._lines(bedoo_dedup_source='file')
        self.assertEqual(len(coda_lines), 1)
        self.assertAlmostEqual(coda_lines.amount, 250.00)
        self.assertFalse(coda_lines.bedoo_dedup_state)
        self.assertEqual(len(self._lines()), 3)
        statement = coda_lines.statement_id
        self.assertAlmostEqual(statement.balance_end_real, TOTAL_123)
        self.assertAlmostEqual(statement.balance_start + coda_lines.amount, statement.balance_end_real)
        self.assertAlmostEqual(self.journal.bedoo_dedup_control_gap, 0.0)
        self.assertIn('2 transaction(s) were already booked', message)

    def test_lines_after_covered_until_are_imported_normally(self):
        """Catches: compare mode applied to CODA lines dated after the day
        Ponto covers, which would swallow a real second transaction that
        resembles one Ponto delivered the day before."""
        self._pull([P2, P1], until='2025-03-11 23:59:59')
        self.assertEqual(self.journal.bedoo_dedup_covered_until, fields.Date.to_date('2025-03-11'))
        repeat = coda_movement(4, '2025-03-12', 250.00, IBAN_CP2, 'INVOICE 2025/0002', e2e='E2E-0002')
        # P2 stays free (no CODA line takes it), so only the date rule keeps
        # the repeat from being matched to it
        self._import(coda_file(0.0, '2025-03-09', 350.0, '2025-03-12', [C1, repeat]))
        coda_lines = self._lines(bedoo_dedup_source='file')
        self.assertEqual(len(coda_lines), 1)
        self.assertEqual(coda_lines.date, fields.Date.to_date('2025-03-12'))
        self.assertFalse(coda_lines.bedoo_dedup_state)

    def test_ambiguous_lines_go_to_review(self):
        """Catches: a CODA line with two equally good Ponto candidates, or with
        one candidate that differs on a key both carry, is skipped or booked
        silently instead of being imported in review with links to the
        candidates; or the review actions (confirm with one candidate, keep)
        do not remove the line, record the alias or clear the review."""
        rent_1 = ponto_txn(11, '2025-03-14', -75.00, IBAN_CP1, 'Rent March')
        rent_2 = ponto_txn(12, '2025-03-14', -75.00, IBAN_CP1, 'Rent March')
        order = ponto_txn(13, '2025-03-14', 60.00, IBAN_CP2, 'Order 12345', e2e='E2E-A')
        refund = ponto_txn(14, '2025-03-14', 30.00, IBAN_CP3, 'Refund 900', e2e='E2E-R')
        self._pull([rent_1, rent_2, order, refund])
        coda = coda_file(
            0.0,
            '2025-03-13',
            -90.0,
            '2025-03-14',
            [
                coda_movement(1, '2025-03-14', -75.00, IBAN_CP1, 'Rent March'),
                coda_movement(2, '2025-03-14', 60.00, IBAN_CP2, 'Order 12345', e2e='E2E-B'),
                coda_movement(3, '2025-03-14', -75.00, IBAN_CP1, 'Rent March refund?'),
            ],
        )
        message = self._import(coda)
        self.assertIn('possible duplicates', message)
        review = self._lines(bedoo_dedup_state='review')
        self.assertEqual(len(review), 3)
        rent_review = review.filtered(lambda line: line.payment_ref == 'Rent March')
        order_review = review.filtered(lambda line: line.amount == 60.0)
        self.assertEqual(len(rent_review.bedoo_dedup_candidate_ids), 2)
        self.assertEqual(order_review.bedoo_dedup_candidate_ids.mapped('payment_ref'), ['Order 12345'])
        self.assertIn('end_to_end', order_review.bedoo_dedup_reason)

        # two candidates: the user must narrow them down first
        with self.assertRaisesRegex(UserError, '2 candidates'):
            rent_review.action_bedoo_dedup_confirm_duplicate()
        kept_candidate = rent_review.bedoo_dedup_candidate_ids[0]
        rent_review.bedoo_dedup_candidate_ids = [fields.Command.set(kept_candidate.ids)]
        rent_import_id = rent_review.unique_import_id
        rent_review.action_bedoo_dedup_confirm_duplicate()
        self.assertFalse(rent_review.exists())
        alias = self.Alias.search([('unique_import_id', '=', rent_import_id)])
        self.assertEqual(alias.line_id, kept_candidate)

        order_import_id = order_review.unique_import_id
        statement = order_review.statement_id
        order_review.action_bedoo_dedup_confirm_duplicate()
        self.assertEqual(self.Alias.search([('unique_import_id', '=', order_import_id)]).source, 'file')
        # the CODA statement keeps the bank's closing balance without the removed lines
        self.assertEqual(len(statement.line_ids), 1)
        self.assertAlmostEqual(
            statement.balance_start + sum(statement.line_ids.mapped('amount')), statement.balance_end_real
        )

        third = self._lines(bedoo_dedup_state='review')
        self.assertEqual(len(third), 1)
        third.action_bedoo_dedup_keep()
        self.assertEqual(third.bedoo_dedup_state, 'kept')
        self.assertFalse(third.bedoo_dedup_candidate_ids)

        # the confirmed duplicates stay out on a re-import, the kept line too
        lines = self._lines()
        with self.assertRaisesRegex(UserError, 'already imported'):
            self._import(coda)
        self.assertEqual(self._lines(), lines)

    def test_covered_until_never_moves_back(self):
        """Catches: a pull of an older range, a failed pull or a pull whose
        range ends in the future moving the covered-until date anywhere but
        forward to the last day Ponto can have delivered."""
        self._pull([P1], until='2025-03-31 23:59:59')
        covered = fields.Date.to_date('2025-03-31')
        self.assertEqual(self.journal.bedoo_dedup_covered_until, covered)

        self._pull([P1], until='2025-03-15 23:59:59')
        self.assertEqual(self.journal.bedoo_dedup_covered_until, covered)

        with self.assertRaises(UserError):
            self._pull([P1], since='2025-04-01 00:00:00', until='2025-04-30 23:59:59', fail=True)
        self.assertEqual(self.journal.bedoo_dedup_covered_until, covered)

        # a range ending at midnight covers the day before only
        self._pull([P1], since='2025-04-01 00:00:00', until='2025-04-10 00:00:00')
        self.assertEqual(self.journal.bedoo_dedup_covered_until, fields.Date.to_date('2025-04-09'))

        self._pull([P1], until='2099-12-31 23:59:59')
        self.assertEqual(self.journal.bedoo_dedup_covered_until, fields.Datetime.now().date())

    def test_balance_gap_is_reported(self):
        """Catches: a CODA closing balance that differs from the books (here
        an opening balance the books never got) passing without a warning to
        the user, a message on the journal and the gap on the journal."""
        self._pull([P3, P2, P1])
        message = self._import(self._coda_123(closing=TOTAL_123 + 10.0, opening=10.0))
        self.assertIn('Gap', message)
        self.assertAlmostEqual(self.journal.bedoo_dedup_control_gap, 10.0)
        self.assertTrue(
            self.journal.message_ids.filtered(lambda msg: 'CODA control' in (msg.body or '') and 'Gap' in msg.body)
        )

    def test_ponto_after_coda_books_nothing_twice(self):
        """Catches: after a Ponto outage bridged with CODA, the transactions
        Ponto delivers late are booked a second time, or a later pull books
        them because their Ponto ids are not kept as aliases."""
        self._import(self._coda_123())  # nothing covered yet: imported as is
        coda_lines = self._lines()
        self.assertEqual(len(coda_lines), 3)

        self._pull([P3, P2, P1])
        self.assertEqual(self._lines(), coda_lines)
        aliases = self.Alias.search([('journal_id', '=', self.journal.id)])
        self.assertEqual(set(aliases.mapped('source')), {'online'})
        self.assertEqual(aliases.line_id, coda_lines)

        self._pull([P3, P2, P1])
        self.assertEqual(self._lines(), coda_lines)

    def test_match_keys_are_configurable(self):
        """Catches: the match keys of the journal being ignored. A different
        counterparty account means another transaction (imported, no review);
        with the end-to-end key switched off a line that only differs on it is
        a match."""
        other_iban = coda_movement(1, '2025-03-11', 250.00, IBAN_CP1, 'INVOICE 2025/0002', e2e='E2E-0002')
        other_e2e = coda_movement(2, '2025-03-10', 100.00, IBAN_CP1, OGM_1, e2e='E2E-OTHER')
        p1 = ponto_txn(1, '2025-03-10', 100.00, IBAN_CP1, OGM_1, structured=True, e2e='E2E-0001')
        self._pull([P2, p1])
        self.journal.bedoo_dedup_match_end_to_end = False
        self._import(coda_file(0.0, '2025-03-09', 350.0, '2025-03-11', [other_iban, other_e2e]))
        coda_lines = self._lines(bedoo_dedup_source='file')
        self.assertEqual(len(coda_lines), 1)
        self.assertEqual(coda_lines.account_number, IBAN_CP1)
        self.assertAlmostEqual(coda_lines.amount, 250.0)
        self.assertFalse(coda_lines.bedoo_dedup_state)

    def test_without_primary_feed_nothing_changes(self):
        """Catches: the module changing imports into a journal without a
        primary feed: there the CODA lines are booked next to the Ponto lines
        exactly as upstream does, nothing goes to review, no alias is stored
        and the file import still switches the journal source."""
        self.journal.bedoo_dedup_primary_feed = 'none'
        self._pull([P3, P2, P1])
        message = self._import(self._coda_123())
        self.assertEqual(len(self._lines()), 6)
        self.assertFalse(self._lines(bedoo_dedup_state='review'))
        self.assertFalse(self.Alias.search([('journal_id', '=', self.journal.id)]))
        self.assertFalse(self.journal.bedoo_dedup_control_date)
        self.assertEqual(message, '')
        self.assertEqual(self.journal.bank_statements_source, 'file_import_oca')

    def test_normalisation(self):
        """Catches: a Belgian structured reference written in another form
        (+++…+++, ***…***, bare digits flagged structured) not reducing to the
        same key, free text not compared case and punctuation blind, or the
        SEPA placeholder NOTPROVIDED counting as an end-to-end id."""
        key = normalize_communication(f'+++{OGM_1[:3]}/{OGM_1[3:7]}/{OGM_1[7:]}+++')
        self.assertEqual(key, OGM_1)
        self.assertEqual(normalize_communication(f'***{OGM_1[:3]}/{OGM_1[3:7]}/{OGM_1[7:]}***'), OGM_1)
        self.assertEqual(normalize_communication(OGM_1, structured=True), OGM_1)
        self.assertEqual(normalize_communication(OGM_1), OGM_1)
        self.assertEqual(normalize_communication('Invoice 2025/0002'), 'INVOICE20250002')
        self.assertFalse(normalize_communication('  '))
        self.assertFalse(normalize_reference('NOTPROVIDED'))
        self.assertEqual(normalize_reference('e2e-0002'), 'E2E0002')
