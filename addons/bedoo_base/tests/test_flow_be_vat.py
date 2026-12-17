"""Belgian VAT and CODA flows on bedoo's own stack (be_comp chart, pinned OCA forks).

These tests guard the Belgian modules at the bedoo level, so that a pin bump that
breaks them is caught even when the modules' own tests change:

- the VAT return as computed by the l10n_be_mis_reports VAT template,
- its Intervat XML export (l10n_be_mis_reports_xml),
- the annual client listing and the intra-EU listing (l10n_be_vat_reports),
- the CODA import (account_statement_import_coda).

Every generated Intervat file is validated against the official schemas
(tests/data/intervat, see test_intervat_schemas.py).

All data is synthetic: fixed dates in 2026, VAT numbers that only pass the checksum.
"""

import base64
from datetime import date

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools.misc import file_open

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from .test_intervat_schemas import assert_intervat_valid

# Synthetic VAT numbers: valid checksum, not looked up anywhere.
VAT_OWN = 'BE0345678997'
VAT_BE_A = 'BE0123456749'
VAT_BE_B = 'BE0234567873'
VAT_BE_C = 'BE0456789034'
VAT_NL = 'NL004495445B01'
VAT_DE = 'DE123456788'
VAT_FR = 'FR40303265045'

Q2_FROM, Q2_TO = date(2026, 4, 1), date(2026, 6, 30)
Q3_FROM, Q3_TO = date(2026, 7, 1), date(2026, 9, 30)
Q4_FROM, Q4_TO = date(2026, 10, 1), date(2026, 12, 31)

NS_VAT = {
    'v': 'http://www.minfin.fgov.be/VATConsignment',
    'c': 'http://www.minfin.fgov.be/InputCommon',
}
NS_LISTING = {
    'l': 'http://www.minfin.fgov.be/ClientListingConsignment',
    'c': 'http://www.minfin.fgov.be/InputCommon',
}
NS_INTRA = {
    'i': 'http://www.minfin.fgov.be/IntraConsignment',
    'c': 'http://www.minfin.fgov.be/InputCommon',
}

# Expected Q2 grids, worked out by hand from the moves created in setUpClass.
EXPECTED_Q2 = {
    'grid_00': 50.0,  # 0% domestic sale
    'grid_01': 200.0,  # 6% sale
    'grid_02': 300.0,  # 12% sale
    'grid_03': 1100.0,  # 21% sales: 1000 + 100
    'grid_44': 400.0,  # intra-EU services
    'grid_46L': 500.0,  # intra-EU goods
    'grid_46T': 150.0,  # intra-EU triangular
    'grid_46': 650.0,
    'grid_47': 250.0,  # export outside the EU
    'grid_49': 100.0,  # sales credit note (base)
    'grid_54': 279.0,  # 210 + 12 + 36 + 21
    'grid_59': 147.0,  # deductible VAT: 84 (goods) + 63 (services)
    'grid_63': 10.5,  # VAT on the purchase credit note
    'grid_64': 21.0,  # VAT on the sales credit note
    'grid_81': 350.0,  # goods bought: 400 - 50 credit note
    'grid_82': 300.0,  # services bought
    'grid_85': 50.0,  # purchase credit note (base)
    'grid_xx': 289.5,  # 54 + 63
    'grid_yy': 168.0,  # 59 + 64
    'grid_71': 121.5,  # VAT payable: xx - yy
}
# Grids that must stay empty in Q2.
EMPTY_Q2 = (
    'grid_45',
    'grid_48',
    'grid_55',
    'grid_56',
    'grid_57',
    'grid_61',
    'grid_62',
    'grid_72',
    'grid_83',
    'grid_84',
    'grid_86',
    'grid_87',
    'grid_88',
)


class BeVatFlowCommon(AccountTestInvoicingCommon):
    """A be_comp company with synthetic partners."""

    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    @AccountTestInvoicingCommon.setup_chart_template('be_comp')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write(
            {
                'vat': VAT_OWN,
                'phone': '+32 470 00 00 00',
                'street': 'Teststraat 1',
                'zip': '1000',
                'city': 'Brussel',
                'email': 'vat@example.com',
            }
        )
        cls.chart = cls.env['account.chart.template']
        cls.income_account = cls.company_data['default_account_revenue']
        cls.expense_account = cls.company_data['default_account_expense']

    @classmethod
    def _partner(cls, name, vat=False, country='be'):
        return cls.env['res.partner'].create(
            {
                'name': name,
                'vat': vat,
                'country_id': cls.env.ref(f'base.{country}').id,
                'invoice_sending_method': 'manual',
                'invoice_edi_format': False,
                'company_id': False,
            }
        )

    @classmethod
    def _move(cls, move_type, partner, invoice_date, amount, tax_xmlid):
        account = cls.income_account if move_type.startswith('out') else cls.expense_account
        move = cls.env['account.move'].create(
            {
                'move_type': move_type,
                'partner_id': partner.id,
                'invoice_date': invoice_date,
                'invoice_line_ids': [
                    (
                        0,
                        0,
                        {
                            'name': 'line',
                            'quantity': 1.0,
                            'price_unit': amount,
                            'account_id': account.id,
                            'tax_ids': [(6, 0, cls.chart.ref(tax_xmlid).ids)],
                        },
                    )
                ],
            }
        )
        move.action_post()
        return move


@tagged('post_install', '-at_install', 'bedoo')
class TestBeVatReturn(BeVatFlowCommon):
    """Quarterly VAT return (MIS template) and its Intervat XML export, plus the
    annual client listing and the intra-EU listing."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customer_a = cls._partner('Customer A', VAT_BE_A)
        cls.customer_b = cls._partner('Customer B', VAT_BE_B)
        cls.customer_c = cls._partner('Customer C', VAT_BE_C)
        cls.customer_nl = cls._partner('Customer NL', VAT_NL, 'nl')
        cls.customer_de = cls._partner('Customer DE', VAT_DE, 'de')
        cls.customer_fr = cls._partner('Customer FR', VAT_FR, 'fr')
        cls.customer_us = cls._partner('Customer US', country='us')
        cls.supplier = cls._partner('Supplier', VAT_BE_B)

        d = date(2026, 5, 15)
        # Q2 sales
        cls._move('out_invoice', cls.customer_a, d, 1000.0, 'attn_VAT-OUT-21-L')
        cls._move('out_invoice', cls.customer_a, d, 200.0, 'attn_VAT-OUT-06-L')
        cls._move('out_refund', cls.customer_a, d, 100.0, 'attn_VAT-OUT-21-L')
        cls._move('out_invoice', cls.customer_b, d, 300.0, 'attn_VAT-OUT-12-L')
        cls._move('out_invoice', cls.customer_b, d, 50.0, 'attn_VAT-OUT-00-L')
        cls._move('out_invoice', cls.customer_c, d, 100.0, 'attn_VAT-OUT-21-S')
        cls._move('out_invoice', cls.customer_nl, d, 400.0, 'attn_VAT-OUT-00-EU-S')
        cls._move('out_invoice', cls.customer_de, d, 500.0, 'attn_VAT-OUT-00-EU-L')
        cls._move('out_invoice', cls.customer_fr, d, 150.0, 'attn_VAT-OUT-00-EU-T')
        cls._move('out_invoice', cls.customer_us, d, 250.0, 'attn_VAT-OUT-00-ROW')
        # Q2 purchases: goods, services, and a credit note on goods
        cls._move('in_invoice', cls.supplier, d, 400.0, 'attn_VAT-IN-V81-21')
        cls._move('in_invoice', cls.supplier, d, 300.0, 'attn_VAT-IN-V82-21-S')
        cls._move('in_refund', cls.supplier, d, 50.0, 'attn_VAT-IN-V81-21')
        # Q3: purchases only, so VAT is recoverable (grid 72)
        cls._move('in_invoice', cls.supplier, date(2026, 8, 10), 1000.0, 'attn_VAT-IN-V81-21')
        # Q4: nothing at all

        cls.vat_report = cls.env.ref('l10n_be_mis_reports.mis_report_vat')
        cls.instance_q2 = cls._mis_instance('VAT 2026 Q2', Q2_FROM, Q2_TO)

    @classmethod
    def _mis_instance(cls, name, date_from, date_to):
        return cls.env['mis.report.instance'].create(
            {
                'name': name,
                'report_id': cls.vat_report.id,
                'date_from': date_from,
                'date_to': date_to,
                'company_id': cls.company.id,
            }
        )

    def _evaluate(self, date_from, date_to):
        aep = self.vat_report._prepare_aep(self.company)
        return self.vat_report.evaluate(aep, date_from, date_to)

    def _render_vat_xml(self, instance, **wizard_values):
        """Render the Intervat VAT XML for ``instance``, validate it against the
        official schema and return its single VATDeclaration element."""
        wizard = (
            self.env['be.vat.declaration.wizard']
            .with_context(active_id=instance.id)
            .create({'period': 'quarter', **wizard_values})
        )
        report = self.env.ref('l10n_be_mis_reports_xml.l10n_be_vat_declaration_xml_report')
        xml, report_format = self.env['ir.actions.report']._render(report.report_name, wizard.ids)
        self.assertEqual(report_format, 'xml')
        root = assert_intervat_valid(self, xml, 'vat')
        self.assertEqual(root.get('VATDeclarationsNbr'), '1')
        declarations = root.findall('v:VATDeclaration', NS_VAT)
        self.assertEqual(len(declarations), 1)
        return declarations[0]

    @staticmethod
    def _xml_amounts(declaration):
        return {a.get('GridNumber'): a.text for a in declaration.findall('v:Data/v:Amount', NS_VAT)}

    def _assert_no_stray_attributes(self, declaration):
        """Every element only carries the attributes it is allowed to have."""
        allowed = {
            'VATDeclaration': {'SequenceNumber', 'DeclarantReference'},
            'Amount': {'GridNumber'},
            'Ask': {'Restitution', 'Payment'},
        }
        for element in declaration.iter():
            local = etree.QName(element).localname
            self.assertLessEqual(set(element.attrib), allowed.get(local, set()), local)

    # ---- VAT return (MIS) ----

    def test_vat_return_grids(self):
        """Regression: the VAT template must follow the sign-less tax tags of
        Odoo >= 18 (l10n-belgium 4746fa9). With the old "+03"/"-03" lookups
        every grid is zero; with a wrong sign, credit notes, purchases or the
        balance (71/72) come out wrong."""
        values = self._evaluate(Q2_FROM, Q2_TO)
        for grid, amount in EXPECTED_Q2.items():
            self.assertAlmostEqual(values[grid], amount, places=2, msg=grid)
        for grid in EMPTY_Q2:
            self.assertFalse(values[grid], grid)

    def test_vat_return_recoverable(self):
        """Regression: a quarter with only purchases gives VAT to recover in
        grid 72 and nothing payable in grid 71 (sign of 59 and of the 71/72
        balance)."""
        values = self._evaluate(Q3_FROM, Q3_TO)
        self.assertAlmostEqual(values['grid_81'], 1000.0, places=2)
        self.assertAlmostEqual(values['grid_59'], 210.0, places=2)
        self.assertAlmostEqual(values['grid_72'], 210.0, places=2)
        self.assertFalse(values['grid_71'])
        for grid in ('grid_00', 'grid_01', 'grid_02', 'grid_03', 'grid_54'):
            self.assertFalse(values[grid], grid)

    # ---- Intervat VAT XML (l10n_be_mis_reports_xml) ----

    def test_vat_xml_export(self):
        """Regression: the Intervat VAT XML is schema-valid and carries exactly
        the MIS grid amounts (grid 00 included: QWeb drops an attribute whose
        value is 0), with Quarter/Year, and no attribute leaked by the QWeb
        t-out=None quirk (an empty grid's GridNumber ending up on the next
        element, e.g. <ClientListingNihil GridNumber="88">)."""
        self.assertTrue(self.instance_q2._is_be_vat_declaration)
        declaration = self._render_vat_xml(self.instance_q2, ask_payment=True)

        self.assertEqual(declaration.findtext('v:Declarant/c:VATNumber', namespaces=NS_VAT), '0345678997')
        self.assertEqual(declaration.findtext('v:Declarant/c:CountryCode', namespaces=NS_VAT), 'BE')
        self.assertEqual(declaration.findtext('v:Period/v:Quarter', namespaces=NS_VAT), '2')
        self.assertEqual(declaration.findtext('v:Period/v:Year', namespaces=NS_VAT), '2026')
        self.assertIsNone(declaration.find('v:Period/v:Month', NS_VAT))

        amounts = self._xml_amounts(declaration)
        values = self._evaluate(Q2_FROM, Q2_TO)
        expected_grids = (
            '00',
            '01',
            '02',
            '03',
            '44',
            '46',
            '47',
            '49',
            '54',
            '59',
            '63',
            '64',
            '71',
            '81',
            '82',
            '85',
        )
        self.assertEqual(
            amounts,
            {str(int(grid)): f"{values['grid_' + grid]:.2f}" for grid in expected_grids},
        )
        self.assertEqual(amounts['3'], '1100.00')
        self.assertEqual(amounts['71'], '121.50')

        nihil = declaration.find('v:ClientListingNihil', NS_VAT)
        self.assertEqual(nihil.attrib, {})
        self.assertEqual(nihil.text, 'NO')
        ask = declaration.find('v:Ask', NS_VAT)
        self.assertEqual(dict(ask.attrib), {'Restitution': 'NO', 'Payment': 'YES'})
        self._assert_no_stray_attributes(declaration)

    def test_vat_xml_refund_request(self):
        """Regression: a quarter with VAT to recover exports grid 72 (not 71),
        asks for restitution, and stays schema-valid."""
        instance = self._mis_instance('VAT 2026 Q3', Q3_FROM, Q3_TO)
        declaration = self._render_vat_xml(instance, ask_restitution=True)
        self.assertEqual(self._xml_amounts(declaration), {'59': '210.00', '72': '210.00', '81': '1000.00'})
        self.assertEqual(declaration.findtext('v:Period/v:Quarter', namespaces=NS_VAT), '3')
        self.assertEqual(dict(declaration.find('v:Ask', NS_VAT).attrib), {'Restitution': 'YES', 'Payment': 'NO'})
        self._assert_no_stray_attributes(declaration)

    def test_vat_xml_nihil_quarter(self):
        """Regression: an empty last quarter with "client listing nihil" is
        still schema-valid: Data needs at least one Amount, so the export
        reports grid 71 at zero (an empty <Data/> is rejected by Intervat)."""
        instance = self._mis_instance('VAT 2026 Q4', Q4_FROM, Q4_TO)
        declaration = self._render_vat_xml(instance, client_listing_nihil=True)
        self.assertEqual(self._xml_amounts(declaration), {'71': '0.00'})
        self.assertEqual(declaration.findtext('v:Period/v:Quarter', namespaces=NS_VAT), '4')
        nihil = declaration.find('v:ClientListingNihil', NS_VAT)
        self.assertEqual((nihil.text, nihil.attrib), ('YES', {}))
        self._assert_no_stray_attributes(declaration)

    # ---- Annual client listing and intra-EU listing (l10n_be_vat_reports) ----

    def test_client_listing(self):
        """Regression: annual client listing per Belgian customer, net of
        credit notes (grid 49 / VAT 64), above the threshold only; the XML
        totals match and the file is schema-valid."""
        listing = self.env['partner.vat.list'].create({'year': '2026', 'limit_amount': 250})
        listing.get_partners()
        clients = {c.vat: (c.turnover, c.vat_amount) for c in listing.partner_ids}
        self.assertEqual(
            clients,
            {
                VAT_BE_A: (1100.0, 201.0),  # 1000 + 200 - 100, VAT 210 + 12 - 21
                VAT_BE_B: (350.0, 36.0),  # 300 + 50 at 0%
            },
        )  # customer C (100) is below the 250 threshold
        self.assertAlmostEqual(listing.total_turnover, 1450.0)
        self.assertAlmostEqual(listing.total_vat, 237.0)

        report = self.env.ref('l10n_be_vat_reports.l10n_be_vat_listing_consignment_xml_report')
        xml, _format = self.env['ir.actions.report']._render(report.report_name, listing.ids)
        root = assert_intervat_valid(self, xml, 'client_listing')
        node = root.find('l:ClientListing', NS_LISTING)
        self.assertEqual(node.get('ClientsNbr'), '2')
        self.assertEqual(node.get('TurnOverSum'), '1450.00')
        self.assertEqual(node.get('VATAmountSum'), '237.00')
        self.assertEqual(node.findtext('l:Period', namespaces=NS_LISTING), '2026')
        self.assertEqual(node.findtext('l:Declarant/c:VATNumber', namespaces=NS_LISTING), '0345678997')
        xml_clients = {}
        for client in node.findall('l:Client', NS_LISTING):
            number = client.find('l:CompanyVATNumber', NS_LISTING)
            self.assertEqual(number.get('issuedBy'), 'BE')
            xml_clients[number.text] = (
                client.findtext('l:TurnOver', namespaces=NS_LISTING),
                client.findtext('l:VATAmount', namespaces=NS_LISTING),
            )
        self.assertEqual(
            xml_clients,
            {
                '0123456749': ('1100.00', '201.00'),
                '0234567873': ('350.00', '36.00'),
            },
        )

    def test_intra_listing(self):
        """Regression: intra-EU listing with the code per tax tag (S for
        services 44, L for goods 46L, T for triangular 46T) and the amounts;
        the XML matches and is schema-valid."""
        wizard = self.env['partner.vat.intra'].create(
            {
                'period_code': '322026',
                'date_start': Q2_FROM,
                'date_end': Q2_TO,
            }
        )
        wizard.get_partners()
        clients = {(c.vat, c.code, c.amount) for c in wizard.client_ids}
        self.assertEqual(
            clients,
            {
                (VAT_NL, 'S', 400.0),
                (VAT_DE, 'L', 500.0),
                (VAT_FR, 'T', 150.0),
            },
        )
        self.assertAlmostEqual(wizard.amount_total, 1050.0)

        report = self.env.ref('l10n_be_vat_reports.l10n_be_vat_intra_consignment_xml_report')
        xml, _format = self.env['ir.actions.report']._render(report.report_name, wizard.ids)
        root = assert_intervat_valid(self, xml, 'intra')
        node = root.find('i:IntraListing', NS_INTRA)
        self.assertEqual(node.get('ClientsNbr'), '3')
        self.assertEqual(node.get('AmountSum'), '1050.00')
        self.assertEqual(node.findtext('i:Period/i:Quarter', namespaces=NS_INTRA), '2')
        self.assertEqual(node.findtext('i:Period/i:Year', namespaces=NS_INTRA), '2026')
        xml_clients = set()
        for client in node.findall('i:IntraClient', NS_INTRA):
            number = client.find('i:CompanyVATNumber', NS_INTRA)
            xml_clients.add(
                (
                    number.get('issuedBy'),
                    number.text,
                    client.findtext('i:Code', namespaces=NS_INTRA),
                    client.findtext('i:Amount', namespaces=NS_INTRA),
                )
            )
        self.assertEqual(
            xml_clients,
            {
                ('NL', '004495445B01', 'S', '400.00'),
                ('DE', '123456788', 'L', '500.00'),
                ('FR', '40303265045', 'T', '150.00'),
            },
        )


@tagged('post_install', '-at_install', 'bedoo')
class TestBeCodaImport(BeVatFlowCommon):
    """CODA import into a Belgian bank journal (the always-available bank fallback)."""

    CODA_FILE = 'account_statement_import_coda/test_coda_file/Ontvangen_CODA.2012-01-11-18.59.15.txt'
    # Account numbers in the module's sample file
    OWN_IBAN = 'BE46737018594236'
    COUNTERPART_IBAN = 'BE61310126985517'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        bank_account = cls.env['res.partner.bank'].create(
            {
                'account_number': cls.OWN_IBAN,
                'partner_id': cls.company.partner_id.id,
                'company_id': cls.company.id,
            }
        )
        cls.journal = cls.env['account.journal'].create(
            {
                'name': 'Bank CODA',
                'code': 'BCODA',
                'type': 'bank',
                'bank_account_id': bank_account.id,
                'company_id': cls.company.id,
            }
        )
        cls.counterpart = cls._partner('Counterpart')
        cls.env['res.partner.bank'].create(
            {
                'account_number': cls.COUNTERPART_IBAN,
                'partner_id': cls.counterpart.id,
            }
        )
        with file_open(cls.CODA_FILE, 'rb') as coda_file:
            cls.coda_data = base64.b64encode(coda_file.read()).decode()

    def _import(self):
        wizard = self.env['account.statement.import'].create(
            {
                'statement_file': self.coda_data,
                'statement_filename': 'statement.cod',
            }
        )
        return wizard.import_file_button()

    def _lines(self):
        return self.env['account.bank.statement.line'].search([('journal_id', '=', self.journal.id)])

    def test_coda_import_and_reimport(self):
        """Regression: a CODA file lands in the journal of its IBAN with the
        bank's balances, and importing it again creates nothing (dedup on
        unique_import_id)."""
        self._import()
        statement = self.env['account.bank.statement'].search([('journal_id', '=', self.journal.id)])
        self.assertEqual(len(statement), 1)
        self.assertAlmostEqual(statement.balance_start, 11812.70, places=2)
        self.assertAlmostEqual(statement.balance_end_real, 13646.05, places=2)
        lines = self._lines()
        self.assertEqual(len(lines), 7)
        self.assertAlmostEqual(sum(lines.mapped('amount')), 1715.11, places=2)
        prefix = f'{self.OWN_IBAN}-{self.journal.id}-'
        self.assertTrue(all(line.unique_import_id.startswith(prefix) for line in lines))

        with self.assertRaisesRegex(UserError, 'already imported'):
            self._import()
        self.assertEqual(self._lines(), lines)
        self.assertEqual(self.env['account.bank.statement'].search_count([('journal_id', '=', self.journal.id)]), 1)

    def test_coda_structured_communication_and_partner(self):
        """Regression: the Belgian structured communication (+++.../.../...+++)
        is the line's payment reference, and the counterparty is matched to
        its partner by IBAN."""
        self._import()
        line = self._lines().filtered(lambda ln: ln.payment_ref == '+++240/2838/42818+++')
        self.assertEqual(len(line), 1)
        self.assertAlmostEqual(line.amount, 3044.45, places=2)
        self.assertEqual(line.partner_id, self.counterpart)
        self.assertEqual(line.account_number, self.COUNTERPART_IBAN)
