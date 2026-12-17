"""Integration test: supplier payment by SEPA credit transfer (pain.001).

Runs the full OCA bank-payment stack (account_payment_mode, account_payment_order,
account_banking_pain_base, account_banking_sepa_credit_transfer) on a fresh company
with the Belgian ``be_comp`` chart: vendor bill -> payment order -> pain.001 file,
validated against the XSD shipped with the module.

All data is synthetic: the IBANs are checksum-valid but made up, the BICs are
well-formed but belong to no bank.
"""

from lxml import etree

from odoo import Command, tools
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

COMPANY_IBAN = 'BE78001000001086'
COMPANY_BIC = 'SYNABEB1XXX'
SUPPLIER_IBAN = 'BE05002000002075'
SUPPLIER_BIC = 'SYNBBEB2XXX'
BILL_REF = 'SUP-2026-001'
BILL_DATE = '2026-06-15'


@tagged('post_install', '-at_install', 'bedoo')
class TestFlowPaymentSepa(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    @AccountTestInvoicingCommon.setup_chart_template('be_comp')
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids += cls.env.ref('account_payment_order.group_account_payment')
        cls.company = cls.company_data['company']
        be = cls.env.ref('base.be')
        # pain.001.001.09 requires the debtor's town and country
        cls.company.partner_id.write(
            {
                'street': 'Teststraat 1',
                'zip': '1000',
                'city': 'Brussel',
                'country_id': be.id,
            }
        )
        Bank = cls.env['res.partner.bank']
        cls.company_bank = Bank.create(
            {
                'account_number': COMPANY_IBAN,
                'bank_name': 'Synthetic Bank A',
                'bank_bic': COMPANY_BIC,
                'partner_id': cls.company.partner_id.id,
                'company_id': cls.company.id,
                'allow_out_payment': True,
            }
        )
        cls.supplier = cls.env['res.partner'].create(
            {
                'name': 'Synthetic Supplier',
                'is_company': True,
                'street': 'Leverancierslaan 2',
                'zip': '9000',
                'city': 'Gent',
                'country_id': be.id,
            }
        )
        cls.supplier_bank = Bank.create(
            {
                'account_number': SUPPLIER_IBAN,
                'bank_name': 'Synthetic Bank B',
                'bank_bic': SUPPLIER_BIC,
                'partner_id': cls.supplier.id,
                'allow_out_payment': True,
            }
        )
        cls.sct_method = cls.env.ref('account_banking_sepa_credit_transfer.sepa_credit_transfer')
        cls.bank_journal = cls.company_data['default_journal_bank']
        cls.bank_journal.bank_account_id = cls.company_bank
        if cls.sct_method not in cls.bank_journal.outbound_payment_method_line_ids.payment_method_id:
            cls.bank_journal.outbound_payment_method_line_ids = [
                Command.create({'payment_method_id': cls.sct_method.id}),
            ]
        cls.payment_mode = cls.env['account.payment.mode'].create(
            {
                'name': 'SEPA credit transfer',
                'company_id': cls.company.id,
                'payment_method_id': cls.sct_method.id,
                'bank_account_link': 'fixed',
                'fixed_journal_id': cls.bank_journal.id,
            }
        )
        cls.supplier.with_company(cls.company).supplier_payment_mode_id = cls.payment_mode
        cls.tax_21 = cls.company_data['default_tax_purchase']

    # ---------------------------------------------------------------- helpers

    def _create_bill(self):
        bill = self.env['account.move'].create(
            {
                'move_type': 'in_invoice',
                'partner_id': self.supplier.id,
                'ref': BILL_REF,
                'invoice_date': BILL_DATE,
                'invoice_line_ids': [
                    Command.create(
                        {
                            'name': 'Consultancy',
                            'account_id': self.company_data['default_account_expense'].id,
                            'price_unit': 1000.0,
                            'quantity': 1,
                            'tax_ids': [Command.set(self.tax_21.ids)],
                        }
                    )
                ],
            }
        )
        bill.action_post()
        return bill

    def _run_order(self, pain_version, **method_vals):
        """Bill -> payment order -> generated file. Returns (bill, order, xml root)."""
        self.sct_method.write({'pain_version': pain_version, **method_vals})
        bill = self._create_bill()
        action = bill.create_account_payment_line()
        order = self.env['account.payment.order'].browse(action['res_id'])
        self.assertEqual(order.payment_mode_id, self.payment_mode)
        self.assertEqual(order.journal_id, self.bank_journal)
        self.assertEqual(order.payment_line_ids.communication, BILL_REF)
        order.draft2open()
        self.assertEqual(order.state, 'open')
        self.assertTrue(order.sepa)
        self.assertRecordValues(order.payment_ids, [{'amount': 1210.0, 'partner_bank_id': self.supplier_bank.id}])
        action = order.open2generated()
        self.assertEqual(order.state, 'generated')
        attachment = self.env['ir.attachment'].browse(action['res_id'])
        self.assertTrue(attachment.name.endswith('.xml'))
        root = etree.fromstring(attachment.raw.content)
        return bill, order, root

    def _assert_xsd_valid(self, root, pain_version):
        xsd_path = self.sct_method.get_xsd_file_path()
        self.assertEqual(xsd_path, f'account_banking_sepa_credit_transfer/data/{pain_version}.xsd')
        with tools.file_open(xsd_path, 'rb') as xsd:
            schema = etree.XMLSchema(etree.parse(xsd))
        self.assertTrue(schema.validate(root), str(schema.error_log))
        self.assertEqual(etree.QName(root).namespace, f'urn:iso:std:iso:20022:tech:xsd:{pain_version}')

    def _assert_content(self, root, bic_tag):
        ns = {'p': etree.QName(root).namespace}

        def texts(xpath):
            return [node.text for node in root.xpath(xpath, namespaces=ns)]

        self.assertEqual(len(root.xpath('//p:PmtInf', namespaces=ns)), 1)
        self.assertEqual(texts('//p:GrpHdr/p:NbOfTxs'), ['1'])
        self.assertEqual(texts('//p:GrpHdr/p:CtrlSum'), ['1210.00'])
        self.assertEqual(texts('//p:PmtInf/p:PmtMtd'), ['TRF'])
        self.assertEqual(texts('//p:PmtInf/p:PmtTpInf/p:SvcLvl/p:Cd'), ['SEPA'])
        self.assertEqual(texts('//p:PmtInf/p:ChrgBr'), ['SLEV'])
        self.assertEqual(texts('//p:DbtrAcct/p:Id/p:IBAN'), [COMPANY_IBAN])
        self.assertEqual(texts(f'//p:DbtrAgt/p:FinInstnId/p:{bic_tag}'), [COMPANY_BIC])
        self.assertEqual(texts('//p:CdtTrfTxInf/p:CdtrAcct/p:Id/p:IBAN'), [SUPPLIER_IBAN])
        self.assertEqual(texts(f'//p:CdtTrfTxInf/p:CdtrAgt/p:FinInstnId/p:{bic_tag}'), [SUPPLIER_BIC])
        self.assertEqual(texts('//p:CdtTrfTxInf/p:Cdtr/p:Nm'), ['Synthetic Supplier'])
        amount = root.xpath('//p:CdtTrfTxInf/p:Amt/p:InstdAmt', namespaces=ns)
        self.assertEqual([(a.text, a.get('Ccy')) for a in amount], [('1210.00', 'EUR')])
        self.assertEqual(texts('//p:CdtTrfTxInf/p:RmtInf/p:Ustrd'), [BILL_REF])
        return ns, texts

    def _assert_bill_paid(self, bill, order):
        order.generated2uploaded()
        self.assertEqual(order.state, 'uploaded')
        self.assertEqual(bill.state, 'posted')
        self.assertEqual(bill.payment_state, 'in_payment')
        self.assertTrue(bill.currency_id.is_zero(bill.amount_residual))

    # ------------------------------------------------------------------ tests

    def test_bill_picks_up_payment_mode_and_bank(self):
        """Catches: the supplier payment mode (former account_payment_partner, now part of
        account_payment_mode on 20.0) or the supplier IBAN no longer reaching the vendor
        bill, and BE 21% purchase VAT not giving 1000 + 210 = 1210."""
        self.assertEqual(self.company.chart_template, 'be_comp')
        self.assertEqual(self.company.country_id.code, 'BE')
        self.assertEqual(self.supplier_bank.account_type, 'iban')
        self.assertEqual(self.company_bank.account_type, 'iban')
        bill = self._create_bill()
        self.assertEqual(bill.payment_mode_id, self.payment_mode)
        self.assertEqual(bill.partner_bank_id, self.supplier_bank)
        self.assertAlmostEqual(bill.amount_untaxed, 1000.0)
        self.assertAlmostEqual(bill.amount_total, 1210.0)

    def test_sct_pain_001_001_03(self):
        """Catches: the payment order flow (draft -> open -> generated -> uploaded) breaking,
        or the default pain.001.001.03 file losing XSD validity or key content (one PmtInf,
        SEPA service level, SLEV, debtor/creditor IBAN+BIC, 1210.00 EUR, bill reference),
        or the bill not ending in_payment with zero residual."""
        self.assertEqual(
            self.env.ref('account_banking_sepa_credit_transfer.sepa_credit_transfer').pain_version,
            'pain.001.001.03',
            'module default pain version changed',
        )
        bill, order, root = self._run_order('pain.001.001.03')
        self._assert_xsd_valid(root, 'pain.001.001.03')
        self._assert_content(root, 'BIC')
        self._assert_bill_paid(bill, order)

    def test_sct_pain_001_001_09(self):
        """Catches: the pain.001.001.09 file (BICFI agents, structured debtor address with
        town and country) losing XSD validity or key
        content, or the order flow breaking for this version."""
        bill, order, root = self._run_order('pain.001.001.09', sepa_pain09_address_mode='minimal')
        self._assert_xsd_valid(root, 'pain.001.001.09')
        ns, texts = self._assert_content(root, 'BICFI')
        self.assertEqual(texts('//p:Dbtr/p:PstlAdr/p:TwnNm'), ['Brussel'])
        self.assertEqual(texts('//p:Dbtr/p:PstlAdr/p:Ctry'), ['BE'])
        self.assertEqual(texts('//p:Cdtr/p:PstlAdr/p:TwnNm'), ['Gent'])
        self._assert_bill_paid(bill, order)

    def test_pain09_address_mode_only_visible_for_pain09(self):
        """Catches a regression of bank-payment commit 6f350371 (OCA#1683): the
        ``sepa_pain09_address_mode`` field must be invisible unless pain_version is
        pain.001.001.09. The old ``modifiers=`` attribute is ignored since 17.0, which
        showed the field for every pain version."""
        arch = self.env['account.payment.method'].get_views([(False, 'form')])['views']['form']['arch']
        nodes = etree.fromstring(arch).xpath("//field[@name='sepa_pain09_address_mode']")
        self.assertEqual(len(nodes), 1)
        node = nodes[0]
        self.assertIsNone(node.get('modifiers'))
        invisible = node.get('invisible')
        self.assertTrue(invisible, 'sepa_pain09_address_mode has no invisible condition')
        for version in ('pain.001.001.03', 'pain.001.001.05', 'pain.001.003.03', False):
            self.assertTrue(safe_eval(invisible, {'pain_version': version}), version)
        self.assertFalse(safe_eval(invisible, {'pain_version': 'pain.001.001.09'}))
