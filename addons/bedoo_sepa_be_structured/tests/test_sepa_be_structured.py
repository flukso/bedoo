"""Belgian structured communication in SEPA credit transfer files.

Vendor bill -> payment order -> pain.001 on a fresh company with the Belgian
``be_comp`` chart. All data is synthetic: the IBANs are checksum-valid but made up,
the BICs are well-formed but belong to no bank, the structured communications are
made up with a correct (or deliberately wrong) mod-97 check.
"""

from lxml import etree

from odoo import Command, tools
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.bedoo_sepa_be_structured.tools import normalize_be_structured_reference

COMPANY_IBAN = 'BE78001000001086'
COMPANY_BIC = 'SYNABEB1XXX'
SUPPLIER_IBAN = 'BE05002000002075'
SUPPLIER_BIC = 'SYNBBEB2XXX'
FOREIGN_IBAN = 'NL36SYNX0123456789'
FOREIGN_BIC = 'SYNXNL2AXXX'
BILL_DATE = '2026-06-15'

BBA_PLUS = '+++020/3430/57642+++'
BBA_PLUS_DIGITS = '020343057642'
BBA_STAR = '***123/4567/89002***'
BBA_STAR_DIGITS = '123456789002'
BBA_BARE = '555000111230'
BBA_OTHER = '+++555/0001/11331+++'
BBA_OTHER_DIGITS = '555000111331'
BBA_WRONG_CHECK = '+++020/3430/57643+++'
FREE_REF = 'SUP-2026-001'


@tagged('post_install', '-at_install', 'bedoo')
class TestSepaBeStructured(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    @AccountTestInvoicingCommon.setup_chart_template('be_comp')
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids += cls.env.ref('account_payment_order.group_account_payment')
        cls.company = cls.company_data['company']
        be = cls.env.ref('base.be')
        # pain.001.001.09 requires the debtor's town and country
        cls.company.partner_id.write({'street': 'Teststraat 1', 'zip': '1000', 'city': 'Brussel', 'country_id': be.id})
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
                'group_lines': True,
            }
        )
        cls.supplier.with_company(cls.company).supplier_payment_mode_id = cls.payment_mode
        cls.tax_21 = cls.company_data['default_tax_purchase']

    # ---------------------------------------------------------------- helpers

    def _create_bill(self, payment_reference, price=1000.0, partner=None):
        bill = self.env['account.move'].create(
            {
                'move_type': 'in_invoice',
                'partner_id': (partner or self.supplier).id,
                'ref': 'Synthetic bill',
                'payment_reference': payment_reference,
                'invoice_date': BILL_DATE,
                'invoice_line_ids': [
                    Command.create(
                        {
                            'name': 'Consultancy',
                            'account_id': self.company_data['default_account_expense'].id,
                            'price_unit': price,
                            'quantity': 1,
                            'tax_ids': [Command.set(self.tax_21.ids)],
                        }
                    )
                ],
            }
        )
        bill.action_post()
        return bill

    def _order_for(self, bills):
        action = bills.create_account_payment_line()
        order = self.env['account.payment.order'].browse(action['res_id'])
        self.assertEqual(order.payment_mode_id, self.payment_mode)
        return order

    def _generate(self, order, pain_version, **method_vals):
        """Confirm and generate the order; return the XSD-validated XML root."""
        self.sct_method.write({'pain_version': pain_version, **method_vals})
        order.draft2open()
        action = order.open2generated()
        self.assertEqual(order.state, 'generated')
        root = etree.fromstring(self.env['ir.attachment'].browse(action['res_id']).raw.content)
        with tools.file_open(self.sct_method.get_xsd_file_path(), 'rb') as xsd:
            schema = etree.XMLSchema(etree.parse(xsd))
        self.assertTrue(schema.validate(root), str(schema.error_log))
        self.assertEqual(etree.QName(root).namespace, f'urn:iso:std:iso:20022:tech:xsd:{pain_version}')
        return root

    def _rmtinf(self, root):
        """One dict per CdtTrfTxInf with its remittance information."""
        ns = {'p': etree.QName(root).namespace}
        result = []
        for tx in root.xpath('//p:CdtTrfTxInf', namespaces=ns):

            def texts(xpath, tx=tx):
                return [node.text for node in tx.xpath(xpath, namespaces=ns)]

            result.append(
                {
                    'ustrd': texts('p:RmtInf/p:Ustrd'),
                    'cd': texts('p:RmtInf/p:Strd/p:CdtrRefInf/p:Tp/p:CdOrPrtry/p:Cd'),
                    'issr': texts('p:RmtInf/p:Strd/p:CdtrRefInf/p:Tp/p:Issr'),
                    'ref': texts('p:RmtInf/p:Strd/p:CdtrRefInf/p:Ref'),
                    'amount': texts('p:Amt/p:InstdAmt'),
                }
            )
        return result

    def _assert_bba_file(self, pain_version, **method_vals):
        order = self._order_for(self._create_bill(BBA_PLUS))
        self.assertRecordValues(
            order.payment_line_ids, [{'communication_type': 'BBA', 'communication': BBA_PLUS_DIGITS}]
        )
        root = self._generate(order, pain_version, **method_vals)
        self.assertEqual(
            self._rmtinf(root),
            [{'ustrd': [], 'cd': ['SCOR'], 'issr': ['BBA'], 'ref': [BBA_PLUS_DIGITS], 'amount': ['1210.00']}],
        )

    # ------------------------------------------------------------------ tests

    def test_normalize_spellings(self):
        """Catches: a spelling of the Belgian structured communication no longer being
        recognised (+++, ***, bare, spaces, no slashes), the 97-instead-of-0 rule being
        lost, or an invalid one (wrong check digit, check 00, mixed delimiters, wrong
        length, letters) being accepted and later sent as a structured reference."""
        for spelling, digits in (
            (BBA_PLUS, BBA_PLUS_DIGITS),
            (BBA_STAR, BBA_STAR_DIGITS),
            (BBA_BARE, BBA_BARE),
            (' +++ 020/3430/57642 +++ ', BBA_PLUS_DIGITS),
            ('+++020343057642+++', BBA_PLUS_DIGITS),
            ('000/0009/70097', '000000970097'),  # remainder 0 -> check digits 97
        ):
            self.assertEqual(normalize_be_structured_reference(spelling), digits, spelling)
        for invalid in (
            BBA_WRONG_CHECK,
            '000000970000',  # remainder 0 written as 00
            '+++020/3430/57642***',
            '+++020/3430/57642',
            '02034305764',
            '0203430576420',
            'RF18 1234 5678 9',
            FREE_REF,
            '',
            False,
            None,
        ):
            self.assertFalse(normalize_be_structured_reference(invalid), invalid)

    def test_bba_pain_001_001_03(self):
        """Catches: a bill paid with +++…+++ landing in RmtInf/Ustrd as free text again
        (pain.001.001.03), or Strd/CdtrRefInf losing Cd SCOR, Issr BBA or the bare
        12-digit Ref, or the file no longer validating against the XSD."""
        self._assert_bba_file('pain.001.001.03')

    def test_bba_pain_001_001_09(self):
        """Catches: the same as the .03 test for pain.001.001.09 (different XSD, same
        Strd/CdtrRefInf/Tp/CdOrPrtry structure)."""
        self._assert_bba_file('pain.001.001.09', sepa_pain09_address_mode='minimal')

    def test_free_text_stays_ustrd(self):
        """Catches a regression on free-text references: they must stay type normal and
        go into Ustrd unchanged, without a Strd block."""
        order = self._order_for(self._create_bill(FREE_REF))
        self.assertRecordValues(order.payment_line_ids, [{'communication_type': 'normal', 'communication': FREE_REF}])
        root = self._generate(order, 'pain.001.001.03')
        self.assertEqual(
            self._rmtinf(root), [{'ustrd': [FREE_REF], 'cd': [], 'issr': [], 'ref': [], 'amount': ['1210.00']}]
        )

    def test_wrong_check_digit_stays_ustrd(self):
        """Catches: a structured-looking reference with a wrong mod-97 check digit being
        sent as a structured creditor reference (the bank would reject it or credit the
        wrong invoice). It must stay free text, as typed, in Ustrd."""
        order = self._order_for(self._create_bill(BBA_WRONG_CHECK))
        self.assertRecordValues(
            order.payment_line_ids, [{'communication_type': 'normal', 'communication': BBA_WRONG_CHECK}]
        )
        root = self._generate(order, 'pain.001.001.03')
        self.assertEqual(
            self._rmtinf(root), [{'ustrd': [BBA_WRONG_CHECK], 'cd': [], 'issr': [], 'ref': [], 'amount': ['1210.00']}]
        )

    def test_foreign_creditor_stays_ustrd(self):
        """Catches: a foreign supplier's 12-digit invoice number that happens to pass
        mod 97 (about 1 in 97) being sent as SCOR/BBA to a non-Belgian bank. Detection
        only applies to Belgian creditor accounts; the reference stays free text."""
        foreign = self.env['res.partner'].create(
            {
                'name': 'Synthetic Foreign Supplier',
                'is_company': True,
                'city': 'Utrecht',
                'country_id': self.env.ref('base.nl').id,
            }
        )
        foreign_bank = self.env['res.partner.bank'].create(
            {
                'account_number': FOREIGN_IBAN,
                'bank_name': 'Synthetic Bank C',
                'bank_bic': FOREIGN_BIC,
                'partner_id': foreign.id,
                'allow_out_payment': True,
            }
        )
        self.assertEqual(foreign_bank.account_type, 'iban')
        foreign.with_company(self.company).supplier_payment_mode_id = self.payment_mode
        order = self._order_for(self._create_bill(BBA_BARE, partner=foreign))
        self.assertRecordValues(
            order.payment_line_ids,
            [{'partner_bank_id': foreign_bank.id, 'communication_type': 'normal', 'communication': BBA_BARE}],
        )
        root = self._generate(order, 'pain.001.001.03')
        self.assertEqual(
            self._rmtinf(root), [{'ustrd': [BBA_BARE], 'cd': [], 'issr': [], 'ref': [], 'amount': ['1210.00']}]
        )
        # a manual BBA entry stays allowed for a foreign creditor (explicit choice)
        order.payment_line_ids.communication_type = 'BBA'
        self.assertEqual(order.payment_line_ids.communication, BBA_BARE)

    def test_star_and_bare_spellings_from_bill(self):
        """Catches: the ***…*** and bare 12-digit spellings on a vendor bill not being
        detected, or reaching the file with their delimiters instead of the 12 digits."""
        bills = self._create_bill(BBA_STAR, 100.0) | self._create_bill(BBA_BARE, 200.0)
        order = self._order_for(bills)
        self.assertRecordValues(
            order.payment_line_ids.sorted('amount_currency'),
            [
                {'communication_type': 'BBA', 'communication': BBA_STAR_DIGITS},
                {'communication_type': 'BBA', 'communication': BBA_BARE},
            ],
        )
        root = self._generate(order, 'pain.001.001.03')
        self.assertCountEqual(
            [(tx['issr'], tx['ref'], tx['ustrd']) for tx in self._rmtinf(root)],
            [(['BBA'], [BBA_STAR_DIGITS], []), (['BBA'], [BBA_BARE], [])],
        )

    def test_structured_lines_not_grouped(self):
        """Catches: two bills of the same supplier with structured communications being
        grouped into one transaction (one Ref would be lost or both joined into an
        invalid Ref). Two free-text bills in the same order do group, which proves
        grouping is active in this setup."""
        bills = (
            self._create_bill(BBA_PLUS, 100.0)
            | self._create_bill(BBA_OTHER, 200.0)
            | self._create_bill('FREE-A', 300.0)
            | self._create_bill('FREE-B', 400.0)
        )
        order = self._order_for(bills)
        self.assertTrue(order.payment_mode_id.group_lines)
        root = self._generate(order, 'pain.001.001.03')
        self.assertEqual(len(order.payment_ids), 3)
        self.assertCountEqual(
            [(tx['amount'], tx['issr'], tx['ref'], tx['ustrd']) for tx in self._rmtinf(root)],
            [
                (['121.00'], ['BBA'], [BBA_PLUS_DIGITS], []),
                (['242.00'], ['BBA'], [BBA_OTHER_DIGITS], []),
                (['847.00'], [], [], ['FREE-A - FREE-B']),
            ],
        )

    def test_manual_entry_validation(self):
        """Catches: a manually typed structured communication not being reduced to its
        12 digits, or an invalid one (wrong check digit, free text, empty) being
        accepted with type BBA, on create and on write. Free type stays unchecked."""
        order = self.env['account.payment.order'].create({'payment_mode_id': self.payment_mode.id})
        Line = self.env['account.payment.line']
        base = {
            'order_id': order.id,
            'partner_id': self.supplier.id,
            'partner_bank_id': self.supplier_bank.id,
            'amount_currency': 50.0,
        }
        line = Line.create({**base, 'communication_type': 'BBA', 'communication': BBA_PLUS})
        self.assertEqual(line.communication, BBA_PLUS_DIGITS)
        line.communication = BBA_STAR
        self.assertEqual(line.communication, BBA_STAR_DIGITS)
        for invalid in (BBA_WRONG_CHECK, FREE_REF, False):
            with self.assertRaises(ValidationError, msg=invalid):
                line.communication = invalid
        with self.assertRaises(ValidationError):
            Line.create({**base, 'communication_type': 'BBA', 'communication': BBA_WRONG_CHECK})

        free = Line.create({**base, 'communication': BBA_WRONG_CHECK})
        self.assertEqual(free.communication_type, 'normal')
        with self.assertRaises(ValidationError):
            free.communication_type = 'BBA'
        free.communication = BBA_OTHER
        self.assertEqual(free.communication, BBA_OTHER, 'free communication must stay as typed')
        free.communication_type = 'BBA'
        self.assertEqual(free.communication, BBA_OTHER_DIGITS)
        # one write on several lines of mixed types: only the BBA ones are normalised
        normal = Line.create({**base, 'communication': FREE_REF})
        (line | free | normal).write({'communication': BBA_PLUS})
        self.assertEqual(line.communication, BBA_PLUS_DIGITS)
        self.assertEqual(free.communication, BBA_PLUS_DIGITS)
        self.assertRecordValues(normal, [{'communication_type': 'normal', 'communication': BBA_PLUS}])
