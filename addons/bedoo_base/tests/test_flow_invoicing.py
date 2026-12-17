"""Invoicing and purchasing flows on bedoo's stack (Belgian chart, Peppol BIS 3).

These replace the functional checks done by hand when Phase 1 was built.
"""

from lxml import etree

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

UBL_NS = {
    'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
    'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
}
PEPPOL_BIS3 = 'urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0'


@tagged('post_install', '-at_install', 'bedoo')
class TestDatabaseChart(TransactionCase):
    def test_main_company_has_localized_chart(self):
        """`bedoo db init` must load the country's chart, never Odoo's generic one.

        Catches the regression where the chart callback was lost (empty chart) or the
        demo data installed generic_coa before l10n_be.
        """
        company = self.env.ref('base.main_company')
        self.assertTrue(company.chart_template, "the main company has no chart of accounts")
        if company.country_id.code == 'BE':
            self.assertEqual(company.chart_template, 'be_comp')
        self.assertNotEqual(company.chart_template, 'generic_coa')
        self.assertTrue(self.env['account.account'].search_count([('company_ids', 'in', company.id)]))


@tagged('post_install', '-at_install', 'bedoo')
class TestFlowInvoicing(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.company.write(
            {
                'vat': 'BE0477472701',
                'street': 'Teststraat 1',
                'zip': '1000',
                'city': 'Brussel',
            }
        )
        cls.customer = cls.env['res.partner'].create(
            {
                'name': 'BE customer',
                'country_id': cls.env.ref('base.be').id,
                'vat': 'BE0123456749',
                'street': 'Klantstraat 2',
                'zip': '9000',
                'city': 'Gent',
                'is_company': True,
            }
        )
        cls.supplier = cls.env['res.partner'].create(
            {
                'name': 'BE supplier',
                'country_id': cls.env.ref('base.be').id,
                'is_company': True,
            }
        )
        cls.company_bank = cls.env['res.partner.bank'].create(
            {
                'account_number': 'BE78001000001086',
                'partner_id': cls.company.partner_id.id,
                'allow_out_payment': True,
            }
        )
        cls.tax_sale_21 = cls.env['account.chart.template'].ref('attn_VAT-OUT-21-L')
        cls.tax_purchase_21 = cls.env['account.chart.template'].ref('attn_VAT-IN-V81-21')

    def _invoice(self, amount=200.0, post=True):
        invoice = self.env['account.move'].create(
            {
                'move_type': 'out_invoice',
                'partner_id': self.customer.id,
                'invoice_date': fields.Date.to_date('2026-03-16'),
                'invoice_line_ids': [
                    Command.create(
                        {
                            'name': 'Consulting',
                            'quantity': 1,
                            'price_unit': amount,
                            'tax_ids': [Command.set(self.tax_sale_21.ids)],
                        }
                    )
                ],
            }
        )
        if post:
            invoice.action_post()
        return invoice

    def test_company_uses_be_chart(self):
        """The Belgian test company gets be_comp: the fixtures below depend on its taxes."""
        self.assertEqual(self.company.chart_template, 'be_comp')

    def test_customer_invoice_be_vat(self):
        """200 + 21% = 242, posted, with the base on grid 03 and the VAT on grid 54.

        Catches changes in the BE chart's sales taxes or their tax report tags.
        """
        invoice = self._invoice()
        self.assertEqual(invoice.state, 'posted')
        self.assertAlmostEqual(invoice.amount_untaxed, 200.0)
        self.assertAlmostEqual(invoice.amount_tax, 42.0)
        self.assertAlmostEqual(invoice.amount_total, 242.0)
        tags = invoice.line_ids.tax_tag_ids.mapped('name')
        self.assertIn('03', tags)
        self.assertIn('54', tags)

    def test_invoice_pdf(self):
        """The invoice PDF renders through wkhtmltopdf (patched qt in the image)."""
        invoice = self._invoice()
        pdf, report_type = (
            self.env['ir.actions.report']
            .with_context(force_report_rendering=True)
            ._render_qweb_pdf('account.account_invoices', invoice.ids)
        )
        self.assertEqual(report_type, 'pdf')
        self.assertTrue(pdf.startswith(b'%PDF-'), "wkhtmltopdf did not produce a PDF")

    def test_peppol_bis3_export(self):
        """Peppol BIS 3 UBL export: no constraint errors, BIS 3 customization id, right totals.

        Catches a broken account_edi_ubl_cii/BE setup (missing VAT, endpoints, tax categories).
        """
        invoice = self._invoice()
        xml, errors = self.env['account.edi.xml.ubl_bis3']._export_invoice(invoice)
        self.assertFalse(errors, f"UBL constraint errors: {errors}")
        tree = etree.fromstring(xml)
        self.assertEqual(tree.findtext('cbc:CustomizationID', namespaces=UBL_NS), PEPPOL_BIS3)
        self.assertEqual(tree.findtext('cbc:ID', namespaces=UBL_NS), invoice.name)
        self.assertEqual(
            float(tree.findtext('cac:LegalMonetaryTotal/cbc:PayableAmount', namespaces=UBL_NS)),
            242.0,
        )
        self.assertEqual(
            float(tree.findtext('cac:TaxTotal/cbc:TaxAmount', namespaces=UBL_NS)),
            42.0,
        )
        self.assertEqual(
            tree.findtext(
                'cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID',
                namespaces=UBL_NS,
            ),
            'BE0477472701',
        )

    def test_invoice_carries_company_iban(self):
        """A customer invoice without a payment mode keeps the company IBAN: on the
        invoice, and as PayeeFinancialAccount in the Peppol UBL.

        Catches account_payment_mode (OCA) emptying the bank account, which made our
        invoices go out without the account to pay to (fixed by bedoo_base defaulting
        keep_partner_bank_without_payment_mode to True).
        """
        self.assertTrue(self.company.keep_partner_bank_without_payment_mode)
        invoice = self._invoice()
        self.assertFalse(invoice.payment_mode_id)
        self.assertEqual(invoice.partner_bank_id, self.company_bank)
        xml, _errors = self.env['account.edi.xml.ubl_bis3']._export_invoice(invoice)
        tree = etree.fromstring(xml)
        self.assertEqual(
            tree.findtext('cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID', namespaces=UBL_NS),
            'BE78001000001086',
        )

    def test_main_company_keeps_invoice_bank_account(self):
        """Existing companies get the setting too (install data / 20.0.0.3.0 migration)."""
        self.assertTrue(self.env.ref('base.main_company').keep_partner_bank_without_payment_mode)

    def test_purchase_order_to_vendor_bill(self):
        """An outgoing PO (no stock) is confirmed and billed: 120 + 21% = 145.20 on a draft bill.

        Catches a regression in the purchase-without-stock setup (purchase_stock must stay
        uninstalled, so bills are made from ordered quantities).
        """
        self.assertNotEqual(
            self.env['ir.module.module'].search([('name', '=', 'purchase_stock')]).state,
            'installed',
        )
        product = self.env['product.product'].create(
            {
                'name': 'Service bought',
                'type': 'service',
                'purchase_method': 'purchase',
                'supplier_taxes_id': [Command.set(self.tax_purchase_21.ids)],
            }
        )
        order = self.env['purchase.order'].create(
            {
                'partner_id': self.supplier.id,
                'company_id': self.company.id,
                'order_line': [
                    Command.create(
                        {
                            'product_id': product.id,
                            'product_qty': 1,
                            'price_unit': 120.0,
                            'tax_ids': [Command.set(self.tax_purchase_21.ids)],
                        }
                    )
                ],
            }
        )
        order.button_confirm()
        self.assertEqual(order.state, 'purchase')
        self.assertAlmostEqual(order.amount_total, 145.2)
        order.action_create_invoice()
        bill = order.invoice_ids
        self.assertEqual(len(bill), 1)
        self.assertEqual(bill.move_type, 'in_invoice')
        self.assertEqual(bill.state, 'draft')
        self.assertAlmostEqual(bill.amount_total, 145.2)
