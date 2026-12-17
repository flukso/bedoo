"""bedoo_ponto_payment: payment orders paid as Ponto bulk payments, pain.001 as fallback.

Runs on a fresh company with the Belgian ``be_comp`` chart. The Ponto API is a fake
object put in place of the ``requests`` module the OCA Ponto module imports, so no
network is reached and the exact requests can be asserted. All data is synthetic:
IBANs are checksum-valid but made up, BICs are well-formed but belong to no bank.
"""

import base64
import json
from datetime import timedelta
from unittest.mock import patch

from lxml import etree

from odoo import Command, fields, tools
from odoo.exceptions import UserError
from odoo.tests import HttpCase, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.bedoo_ponto_payment.models.account_payment_order import (
    be_structured_digits,
    ponto_status_to_state,
    ponto_text,
)

PONTO_MODULE = 'odoo.addons.account_statement_import_online_ponto.models.ponto_interface'
PONTO = 'https://api.myponto.com'

COMPANY_IBAN = 'BE78001000001086'
COMPANY_BIC = 'SYNABEB1XXX'
SUPPLIER_A_IBAN = 'BE05002000002075'
SUPPLIER_A_BIC = 'SYNBBEB2XXX'
SUPPLIER_B_IBAN = 'BE32000000000202'
BILL_DATE = '2026-06-15'
REF_A = 'SUP-2026-001'
# valid Belgian structured communication (0123456789 mod 97 = 39)
STRUCTURED_B = '+++012/3456/78939+++'
STRUCTURED_B_DIGITS = '012345678939'

CLIENT_ID = 'test-client-id'
CLIENT_SECRET = 'test-client-secret'
TOKEN = 'test-token'


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self.text = json.dumps(payload)


class FakePonto:
    """The Ponto API as far as the OCA module and this module use it, without network."""

    account_id = '00000000-0000-4000-8000-0000000000a1'
    institution_id = '00000000-0000-4000-8000-0000000000f1'

    def __init__(self, status='unsigned', institution=None, bulk_http=201, redirect=True):
        self.status = status
        self.institution = {'name': 'Synthetic Bank A', 'bulkPaymentsEnabled': True, 'paymentsEnabled': True}
        self.institution.update(institution or {})
        self.bulk_http = bulk_http
        self.redirect = redirect
        self.calls = []  # (method, url, kwargs)
        self.created = []  # decoded bulk payment payloads
        self.deleted = []

    def bulk_id(self, n):
        return f'00000000-0000-4000-8000-0000000000c{n}'

    def redirect_url(self, bulk_id):
        return f'https://authorize.example.test/sandbox/accounts/{self.account_id}/bulk-payments/{bulk_id}'

    def post(self, url, params=None, data=None, headers=None, timeout=None):
        self.calls.append(('POST', url, {'params': params, 'headers': headers}))
        if url == f'{PONTO}/oauth2/token':
            return FakeResponse({'access_token': TOKEN, 'expires_in': 1799, 'scope': 'ai pi', 'token_type': 'bearer'})
        assert url == f'{PONTO}/accounts/{self.account_id}/bulk-payments', url
        if self.bulk_http != 201:
            return FakeResponse({'errors': [{'code': 'forbidden'}]}, self.bulk_http)
        payload = json.loads(data)
        self.created.append(payload)
        bulk_id = self.bulk_id(len(self.created))
        attributes = {k: v for k, v in payload['data']['attributes'].items() if k not in ('payments', 'redirectUri')}
        body = {'data': {'type': 'bulkPayment', 'id': bulk_id, 'attributes': dict(attributes, status='unsigned')}}
        if self.redirect:
            body['data']['links'] = {'redirect': self.redirect_url(bulk_id)}
        return FakeResponse(body, 201)

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(('GET', url, {'params': params, 'headers': headers}))
        if url == f'{PONTO}/accounts':
            return FakeResponse({'data': [{'id': self.account_id, 'attributes': {'reference': COMPANY_IBAN}}]})
        if url == f'{PONTO}/accounts/{self.account_id}':
            return FakeResponse(
                {
                    'data': {
                        'type': 'account',
                        'id': self.account_id,
                        'attributes': {'reference': COMPANY_IBAN, 'currency': 'EUR'},
                        'relationships': {
                            'financialInstitution': {
                                'data': {'type': 'financialInstitution', 'id': self.institution_id}
                            }
                        },
                    }
                }
            )
        if url == f'{PONTO}/financial-institutions/{self.institution_id}':
            return FakeResponse(
                {'data': {'type': 'financialInstitution', 'id': self.institution_id, 'attributes': self.institution}}
            )
        prefix = f'{PONTO}/accounts/{self.account_id}/bulk-payments/'
        assert url.startswith(prefix), url
        return FakeResponse(
            {'data': {'type': 'bulkPayment', 'id': url[len(prefix) :], 'attributes': {'status': self.status}}}
        )

    def delete(self, url, headers=None, timeout=None):
        self.calls.append(('DELETE', url, {'headers': headers}))
        self.deleted.append(url)
        return FakeResponse({'data': {'type': 'bulkPayment', 'id': url.rsplit('/', 1)[1]}})

    def urls(self, method=None):
        return [(m, u) for m, u, _kw in self.calls if method in (None, m)]


class PontoPaymentCase(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    @AccountTestInvoicingCommon.setup_chart_template('be_comp')
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids += cls.env.ref('account_payment_order.group_account_payment')
        cls.company = cls.company_data['company']
        be = cls.env.ref('base.be')
        cls.company.partner_id.write({'street': 'Teststraat 1', 'zip': '1000', 'city': 'Brussel', 'country_id': be.id})
        Bank = cls.env['res.partner.bank']
        cls.company_bank = Bank.create(
            {
                'account_number': COMPANY_IBAN,
                'bank_bic': COMPANY_BIC,
                'partner_id': cls.company.partner_id.id,
                'company_id': cls.company.id,
                'allow_out_payment': True,
            }
        )
        Partner = cls.env['res.partner']
        cls.supplier_a = Partner.create(
            {'name': 'Synthetic Supplier A', 'is_company': True, 'city': 'Gent', 'country_id': be.id}
        )
        cls.supplier_b = Partner.create(
            # non-ASCII and over 60 characters: Ponto wants a restricted character set
            {
                'name': 'Synthétique Fournisseur B & Co — Société à responsabilité limitée (BV)',
                'is_company': True,
                'city': 'Liège',
                'country_id': be.id,
            }
        )
        cls.bank_a = Bank.create(
            {
                'account_number': SUPPLIER_A_IBAN,
                'bank_bic': SUPPLIER_A_BIC,
                'partner_id': cls.supplier_a.id,
                'allow_out_payment': True,
            }
        )
        cls.bank_b = Bank.create(
            {'account_number': SUPPLIER_B_IBAN, 'partner_id': cls.supplier_b.id, 'allow_out_payment': True}
        )
        cls.sct_method = cls.env.ref('account_banking_sepa_credit_transfer.sepa_credit_transfer')
        cls.bank_journal = cls.company_data['default_journal_bank']
        cls.bank_journal.bank_account_id = cls.company_bank
        if cls.sct_method not in cls.bank_journal.outbound_payment_method_line_ids.payment_method_id:
            cls.bank_journal.outbound_payment_method_line_ids = [
                Command.create({'payment_method_id': cls.sct_method.id}),
            ]
        Mode = cls.env['account.payment.mode']
        mode_vals = {
            'company_id': cls.company.id,
            'payment_method_id': cls.sct_method.id,
            'bank_account_link': 'fixed',
            'fixed_journal_id': cls.bank_journal.id,
            'default_date_prefered': 'now',
        }
        cls.ponto_mode = Mode.create(dict(mode_vals, name='SEPA through Ponto', ponto_bulk_payment=True))
        cls.file_mode = Mode.create(dict(mode_vals, name='SEPA file'))
        for supplier in cls.supplier_a + cls.supplier_b:
            supplier.with_company(cls.company).supplier_payment_mode_id = cls.ponto_mode
        cls.bank_journal.write({'bank_statements_source': 'online', 'online_bank_statement_provider': 'ponto'})
        cls.provider = cls.bank_journal.online_bank_statement_provider_id
        cls.provider.write({'username': CLIENT_ID, 'password': CLIENT_SECRET})

    # ---------------------------------------------------------------- helpers

    def _bill(self, partner, price, ref=None, payment_reference=None, mode=None, due=None):
        vals = {
            'move_type': 'in_invoice',
            'partner_id': partner.id,
            'ref': ref,
            'invoice_date': BILL_DATE if not due else fields.Date.context_today(self.env.user),
            'invoice_line_ids': [
                Command.create(
                    {
                        'name': 'Consultancy',
                        'account_id': self.company_data['default_account_expense'].id,
                        'price_unit': price,
                        'quantity': 1,
                        'tax_ids': [Command.set(self.company_data['default_tax_purchase'].ids)],
                    }
                )
            ],
        }
        if payment_reference:
            vals['payment_reference'] = payment_reference
        if mode:
            vals['payment_mode_id'] = mode.id
        if due:
            vals.update({'invoice_payment_term_id': False, 'invoice_date_due': due})
        bill = self.env['account.move'].create(vals)
        bill.action_post()
        return bill

    def _order(self, bills, confirm=True, **order_vals):
        action = bills.create_account_payment_line()
        order = self.env['account.payment.order'].browse(action['res_id'])
        if order_vals:
            order.write(order_vals)
        if confirm:
            order.draft2open()
        return order

    def _two_bill_order(self, **order_vals):
        bills = self._bill(self.supplier_a, 1000.0, ref=REF_A) + self._bill(
            self.supplier_b, 500.0, ref='B-77', payment_reference=STRUCTURED_B
        )
        return bills, self._order(bills, **order_vals)

    def _send(self, order, fake):
        with patch(f'{PONTO_MODULE}.requests', fake):
            return order.action_ponto_send()

    def _refresh(self, order, fake, status):
        fake.status = status
        with patch(f'{PONTO_MODULE}.requests', fake):
            order.action_ponto_refresh()

    def _cron(self, fake, status):
        fake.status = status
        with patch(f'{PONTO_MODULE}.requests', fake):
            self.env['account.payment.order']._cron_ponto_refresh_status()


@tagged('post_install', '-at_install', 'bedoo')
class TestPontoPayment(PontoPaymentCase):
    def test_send_exact_bulk_payment_request(self):
        """Catches: a wrong or incomplete bulk payment request (amounts, IBANs, BIC only when
        known, names cleaned to Ponto's character set and 60 characters, unstructured vs
        Belgian structured remittance, end-to-end id, order reference, redirect URI, batch
        booking, no execution date for an immediate order), credentials not taken from the
        provider (Basic client id/secret, client_credentials grant), the bearer token not
        used, or the bulk payment id / signing link not stored and opened."""
        bills, order = self._two_bill_order()
        self.assertTrue(order.ponto_available)
        fake = FakePonto()
        action = self._send(order, fake)

        token_calls = [kw for m, u, kw in fake.calls if u == f'{PONTO}/oauth2/token']
        self.assertEqual(len(token_calls), 1)
        basic = base64.b64encode(f'{CLIENT_ID}:{CLIENT_SECRET}'.encode()).decode()
        self.assertEqual(token_calls[0]['params'], {'grant_type': 'client_credentials'})
        self.assertEqual(token_calls[0]['headers']['Authorization'], f'Basic {basic}')
        bulk_call = [kw for m, u, kw in fake.calls if u.endswith('/bulk-payments')]
        self.assertEqual(bulk_call[0]['headers']['Authorization'], f'Bearer {TOKEN}')
        self.assertEqual(bulk_call[0]['headers']['Content-Type'], 'application/json')
        self.assertEqual(
            fake.urls(),
            [
                ('POST', f'{PONTO}/oauth2/token'),
                ('GET', f'{PONTO}/accounts'),
                ('GET', f'{PONTO}/accounts/{fake.account_id}'),
                ('GET', f'{PONTO}/financial-institutions/{fake.institution_id}'),
                ('POST', f'{PONTO}/accounts/{fake.account_id}/bulk-payments'),
            ],
        )

        pay_a = order.payment_ids.filtered(lambda p: p.partner_id == self.supplier_a)
        pay_b = order.payment_ids.filtered(lambda p: p.partner_id == self.supplier_b)
        expected = {
            pay_a: {
                'currency': 'EUR',
                'amount': 1210.0,
                'creditorName': 'Synthetic Supplier A',
                'creditorAccountReference': SUPPLIER_A_IBAN,
                'creditorAccountReferenceType': 'IBAN',
                'remittanceInformation': REF_A,
                'remittanceInformationType': 'unstructured',
                'endToEndId': str(pay_a.id),
                'creditorAgent': SUPPLIER_A_BIC,
                'creditorAgentType': 'BIC',
            },
            pay_b: {
                'currency': 'EUR',
                'amount': 605.0,
                'creditorName': 'Synthetique Fournisseur B Co -- Societe a responsabilite lim',
                'creditorAccountReference': SUPPLIER_B_IBAN,
                'creditorAccountReferenceType': 'IBAN',
                'remittanceInformation': STRUCTURED_B_DIGITS,
                'remittanceInformationType': 'structured',
                'endToEndId': str(pay_b.id),
            },
        }
        self.assertEqual(
            fake.created,
            [
                {
                    'data': {
                        'type': 'bulkPayment',
                        'attributes': {
                            'reference': order.name,
                            'redirectUri': f'{order.get_base_url()}/bedoo_ponto_payment/return/{order.id}',
                            'batchBookingPreferred': bool(order.batch_booking),
                            'payments': [expected[p] for p in order.payment_ids.sorted('id')],
                        },
                    }
                }
            ],
        )
        self.assertEqual(len(expected[pay_b]['creditorName']), 60)

        bulk_id = fake.bulk_id(1)
        self.assertRecordValues(
            order,
            [
                {
                    'state': 'generated',
                    'ponto_state': 'unsigned',
                    'ponto_status': 'unsigned',
                    'ponto_bulk_payment_id': bulk_id,
                    'ponto_account_id': fake.account_id,
                    'ponto_redirect_url': fake.redirect_url(bulk_id),
                    'payment_file_generated': False,
                }
            ],
        )
        self.assertEqual(action, {'type': 'ir.actions.act_url', 'url': fake.redirect_url(bulk_id), 'target': 'self'})
        # nothing is posted before the bank accepts
        self.assertTrue(all(bill.payment_state == 'not_paid' for bill in bills))

    def test_fixed_future_date_is_requested_execution_date(self):
        """Catches: a fixed future execution date not sent as requestedExecutionDate, or a
        future-dated bulk payment sent to a bank Ponto says cannot execute it later."""
        future = fields.Date.context_today(self.env.user) + timedelta(days=10)
        _bills, order = self._two_bill_order(date_prefered='fixed', date_scheduled=future)
        fake = FakePonto()
        self._send(order, fake)
        self.assertEqual(fake.created[0]['data']['attributes']['requestedExecutionDate'], fields.Date.to_string(future))

        _bills, order2 = self._two_bill_order(date_prefered='fixed', date_scheduled=future)
        refusing = FakePonto(institution={'futureDatedPaymentsAllowed': False})
        with self.assertRaisesRegex(UserError, 'future-dated'):
            self._send(order2, refusing)
        self.assertEqual(refusing.created, [])
        self.assertFalse(order2.ponto_bulk_payment_id)

    def test_different_due_dates_are_refused_before_any_call(self):
        """Catches: payments with different requested dates squeezed into one bulk payment
        (which has a single execution date), or Ponto contacted before the order is valid."""
        today = fields.Date.context_today(self.env.user)
        bills = self._bill(self.supplier_a, 100.0, ref='D1', due=today + timedelta(days=5)) + self._bill(
            self.supplier_b, 100.0, ref='D2', due=today + timedelta(days=9)
        )
        order = self._order(bills, date_prefered='due')
        fake = FakePonto()
        with self.assertRaisesRegex(UserError, 'different execution dates'):
            self._send(order, fake)
        self.assertEqual(fake.calls, [])
        self.assertEqual(order.state, 'open')

    def test_accepted_marks_order_uploaded_and_bills_paid(self):
        """Catches: an accepted bulk payment not turning the order into 'uploaded' with its
        payments posted and reconciled (bills in payment), or accepted orders still polled."""
        bills, order = self._two_bill_order()
        fake = FakePonto()
        self._send(order, fake)
        self._refresh(order, fake, 'accepted-settlement-in-process')
        self.assertRecordValues(
            order, [{'state': 'uploaded', 'ponto_state': 'accepted', 'ponto_status': 'accepted-settlement-in-process'}]
        )
        self.assertEqual(set(bills.mapped('payment_state')), {'in_payment'})
        self.assertTrue(all(bill.currency_id.is_zero(bill.amount_residual) for bill in bills))
        calls = len(fake.calls)
        self._cron(fake, 'rejected')
        self.assertEqual(len(fake.calls), calls, 'a final Ponto status must not be polled again')
        self.assertEqual(order.state, 'uploaded')

    def test_cron_follows_pending_to_accepted(self):
        """Catches: the cron not polling unsigned/pending bulk payments, transitional statuses
        (waiting-for-signature, partial-acceptance) treated as final, or an accepted-* status
        other than settlement not recognised."""
        _bills, order = self._two_bill_order()
        fake = FakePonto()
        self._send(order, fake)
        self._cron(fake, 'waiting-for-signature')
        self.assertRecordValues(order, [{'state': 'generated', 'ponto_state': 'pending'}])
        self._cron(fake, 'partial-acceptance')
        self.assertRecordValues(order, [{'state': 'generated', 'ponto_state': 'pending'}])
        self._cron(fake, 'accepted-technical-validation')
        self.assertRecordValues(order, [{'state': 'uploaded', 'ponto_state': 'accepted'}])
        self.assertEqual(
            fake.urls('GET')[-1], ('GET', f'{PONTO}/accounts/{fake.account_id}/bulk-payments/{fake.bulk_id(1)}')
        )

    def test_rejected_allows_retry_and_file_fallback(self):
        """Catches: a rejected bulk payment leaving the order stuck, Ponto not retryable, or
        the pain.001 fallback not available after a rejection."""
        _bills, order = self._two_bill_order()
        fake = FakePonto()
        self._send(order, fake)
        self._refresh(order, fake, 'rejected')
        self.assertRecordValues(order, [{'state': 'open', 'ponto_state': 'rejected'}])
        # retry through Ponto: a new bulk payment replaces the rejected one
        self._send(order, fake)
        self.assertEqual(len(fake.created), 2)
        self.assertRecordValues(
            order, [{'state': 'generated', 'ponto_state': 'unsigned', 'ponto_bulk_payment_id': fake.bulk_id(2)}]
        )
        self._refresh(order, fake, 'rejected')
        # fall back to the file
        action = order.open2generated()
        self.assertEqual(order.state, 'generated')
        self.assertTrue(order.payment_file_generated)
        attachment = self.env['ir.attachment'].browse(action['res_id'])
        self.assertTrue(attachment.name.endswith('.xml'))

    def test_no_payment_file_while_ponto_may_pay(self):
        """Catches the double payment Ponto -> file: generating a pain.001 file, marking the
        order uploaded by hand, or cancelling the order while a Ponto bulk payment is
        unsigned/pending, and a new file or bulk payment after Ponto accepted it (even after
        cancel and back to draft)."""
        _bills, order = self._two_bill_order()
        fake = FakePonto()
        self._send(order, fake)
        for status in ('unsigned', 'pending'):
            order.ponto_state = status
            with self.assertRaisesRegex(UserError, 'pay the suppliers twice'):
                order.open2generated()
            with self.assertRaisesRegex(UserError, 'waiting for Ponto'):
                order.generated2uploaded()
            with self.assertRaisesRegex(UserError, 'not final yet'):
                order.action_cancel()
            with self.assertRaisesRegex(UserError, 'already has a Ponto bulk payment'):
                self._send(order, fake)
        order.ponto_state = 'unsigned'
        self._refresh(order, fake, 'accepted-customer-profile')
        self.assertEqual(order.state, 'uploaded')
        order.action_uploaded_cancel()
        order.cancel2draft()
        order.draft2open()
        with self.assertRaisesRegex(UserError, 'pay the suppliers twice'):
            order.open2generated()
        with self.assertRaisesRegex(UserError, 'already has a Ponto bulk payment'):
            self._send(order, fake)
        self.assertEqual(len(fake.created), 1)

    def test_no_ponto_after_payment_file(self):
        """Catches the double payment file -> Ponto: sending an order to Ponto after a
        pain.001 file was generated for it, also after cancel, back to draft and confirm."""
        _bills, order = self._two_bill_order()
        order.open2generated()
        fake = FakePonto()
        with self.assertRaisesRegex(UserError, 'payment file was already generated'):
            self._send(order, fake)
        order.action_cancel()
        order.cancel2draft()
        order.draft2open()
        with self.assertRaisesRegex(UserError, 'payment file was already generated'):
            self._send(order, fake)
        self.assertEqual(fake.calls, [])

    def test_cancel_unsigned_bulk_payment_at_ponto(self):
        """Catches: "Cancel Ponto payment" not deleting the unsigned bulk payment at Ponto,
        not re-reading the status first, or not giving the file fallback back."""
        _bills, order = self._two_bill_order()
        fake = FakePonto()
        self._send(order, fake)
        with patch(f'{PONTO_MODULE}.requests', fake):
            order.action_ponto_cancel()
        bulk_url = f'{PONTO}/accounts/{fake.account_id}/bulk-payments/{fake.bulk_id(1)}'
        self.assertEqual(fake.urls()[-3:], [('POST', f'{PONTO}/oauth2/token'), ('GET', bulk_url), ('DELETE', bulk_url)])
        self.assertRecordValues(order, [{'state': 'open', 'ponto_state': 'cancelled'}])
        order.open2generated()
        self.assertEqual(order.state, 'generated')

        # signed in the meantime: nothing is deleted
        _bills, order2 = self._two_bill_order()
        self._send(order2, fake)
        fake.status = 'pending'
        with patch(f'{PONTO_MODULE}.requests', fake):
            order2.action_ponto_cancel()
        self.assertEqual(len(fake.deleted), 1)
        self.assertRecordValues(order2, [{'state': 'generated', 'ponto_state': 'pending'}])

    def test_bank_without_bulk_payments_is_refused(self):
        """Catches: a bulk payment created on an account whose bank Ponto reports without
        bulk payment support (support varies per bank), instead of pointing to the file."""
        _bills, order = self._two_bill_order()
        fake = FakePonto(institution={'bulkPaymentsEnabled': False})
        with self.assertRaisesRegex(UserError, 'does not support bulk payments'):
            self._send(order, fake)
        self.assertEqual(fake.created, [])
        self.assertRecordValues(order, [{'state': 'open', 'ponto_state': False, 'ponto_bulk_payment_id': False}])

    def test_missing_payment_scope_gives_hint(self):
        """Catches: a 403 from Ponto (integration without the payment initiation scope, or
        payments not activated) shown without the hint, or leaving a half-sent order."""
        _bills, order = self._two_bill_order()
        fake = FakePonto(bulk_http=403)
        with self.assertRaisesRegex(UserError, 'payment initiation scope'):
            self._send(order, fake)
        self.assertRecordValues(order, [{'state': 'open', 'ponto_state': False}])

    def test_purged_provider_blocks_ponto(self):
        """Catches: a restored non-prod copy (bedoo_base purge_bank_credentials) still
        sending to Ponto or opening the signing page of a real bulk payment."""
        _bills, order = self._two_bill_order()
        fake = FakePonto()
        self._send(order, fake)
        if 'bedoo.maintenance' in self.env:
            self.env['bedoo.maintenance'].sudo().purge_bank_credentials()
        else:
            self.provider.write({'username': False, 'password': False, 'active': False})
        self.assertFalse(self.provider.active)
        with self.assertRaisesRegex(UserError, 'inactive or has no credentials'):
            order.action_ponto_open_redirect()
        _bills, order2 = self._two_bill_order()
        calls = len(fake.calls)
        with self.assertRaisesRegex(UserError, 'inactive or has no credentials'):
            self._send(order2, fake)
        self.assertEqual(len(fake.calls), calls)

    def test_file_order_without_ponto_still_generates_pain001(self):
        """Catches a regression of the standard SEPA flow: an order whose payment mode does
        not use Ponto must not offer it, and must still produce an XSD-valid pain.001 file
        and end uploaded."""
        bill = self._bill(self.supplier_a, 1000.0, ref=REF_A, mode=self.file_mode)
        order = self._order(bill)
        self.assertEqual(order.payment_mode_id, self.file_mode)
        self.assertFalse(order.ponto_available)
        with self.assertRaisesRegex(UserError, 'cannot be paid through Ponto'):
            self._send(order, FakePonto())
        action = order.open2generated()
        root = etree.fromstring(self.env['ir.attachment'].browse(action['res_id']).raw.content)
        with tools.file_open(self.sct_method.get_xsd_file_path(), 'rb') as xsd:
            schema = etree.XMLSchema(etree.parse(xsd))
        self.assertTrue(schema.validate(root), str(schema.error_log))
        ns = {'p': etree.QName(root).namespace}
        self.assertEqual([n.text for n in root.xpath('//p:CdtrAcct/p:Id/p:IBAN', namespaces=ns)], [SUPPLIER_A_IBAN])
        self.assertEqual([n.text for n in root.xpath('//p:RmtInf/p:Ustrd', namespaces=ns)], [REF_A])
        order.generated2uploaded()
        self.assertEqual(order.state, 'uploaded')
        self.assertEqual(bill.payment_state, 'in_payment')

    def test_structured_communication_type_and_helpers(self):
        """Catches: a payment line with a structured communication type sent as free text,
        a 12-digit free text taken for a structured reference, a wrong mod-97 check, or a
        Ponto status mapped to the wrong order state."""
        bill = self._bill(self.supplier_b, 100.0, ref='X')
        order = self._order(bill, confirm=False)
        order.payment_line_ids.write({'communication': '111/2223/33491', 'communication_type': 'structured'})
        order.draft2open()
        self.assertEqual(order._ponto_remittance(order.payment_ids), ('structured', '111222333491'))
        order.action_cancel()
        order.cancel2draft()
        order.payment_line_ids.write({'communication': '111222333491', 'communication_type': 'normal'})
        order.draft2open()
        self.assertEqual(order._ponto_remittance(order.payment_ids), ('unstructured', '111222333491'))

        self.assertEqual(be_structured_digits(STRUCTURED_B), STRUCTURED_B_DIGITS)
        self.assertEqual(be_structured_digits('***012/3456/78939***'), STRUCTURED_B_DIGITS)
        self.assertEqual(be_structured_digits('+++012/3456/78938+++'), '')
        self.assertEqual(be_structured_digits('012345678939'), '')
        self.assertEqual(be_structured_digits('012345678939', strict=False), STRUCTURED_B_DIGITS)
        # 97 when the remainder is 0: 0000000097 mod 97 = 0
        self.assertEqual(be_structured_digits('+++000/0000/09797+++'), '000000009797')
        self.assertEqual(ponto_text('Café "Ølé" & co; #1', 140), 'Cafe Ole co 1')
        self.assertEqual(ponto_text('x' * 200, 140), 'x' * 140)
        for status, state in [
            ('unsigned', 'unsigned'),
            ('received', 'pending'),
            ('pending', 'pending'),
            ('waiting-for-signature', 'pending'),
            ('partial-acceptance', 'pending'),
            ('unknown', 'pending'),
            ('accepted-settlement-completed', 'accepted'),
            ('accepted-with-change', 'accepted'),
            ('rejected', 'rejected'),
            ('cancelled', 'cancelled'),
        ]:
            self.assertEqual(ponto_status_to_state(status), state, status)


@tagged('post_install', '-at_install', 'bedoo')
class TestPontoReturnRoute(PontoPaymentCase, HttpCase):
    def test_return_route_refreshes_and_opens_order(self):
        """Catches: the redirect target Ponto sends the signatory back to not existing, not
        requiring a login, not reading the status from Ponto, or not landing on the order."""
        _bills, order = self._two_bill_order()
        fake = FakePonto()
        self._send(order, fake)
        url = f'/bedoo_ponto_payment/return/{order.id}'
        response = self.url_open(url, allow_redirects=False)
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('/web/login', response.headers['Location'])

        self.authenticate(self.env.user.login, self.env.user.login)
        fake.status = 'accepted-settlement-in-process'
        with patch(f'{PONTO_MODULE}.requests', fake):
            response = self.url_open(url, allow_redirects=False)
        self.assertIn(response.status_code, (302, 303))
        self.assertTrue(response.headers['Location'].endswith(f'/odoo/account.payment.order/{order.id}'))
        order.invalidate_recordset()
        self.assertRecordValues(order, [{'state': 'uploaded', 'ponto_state': 'accepted'}])

        response = self.url_open('/bedoo_ponto_payment/return/999999999', allow_redirects=False)
        self.assertTrue(response.headers['Location'].endswith('/odoo'))
