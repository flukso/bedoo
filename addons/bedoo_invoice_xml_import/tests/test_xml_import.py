"""Bulk UBL import and hard deduplication across every UBL import path.

The UBL files are real Peppol BIS 3 exports made by Odoo's own exporter from two other test
companies: "previous system" (the same legal entity as the importing company, standing in for
the invoicing system used before bedoo) and an unrelated supplier. A few edge cases are derived
from them by editing the XML.
"""

import base64
import io
import os
import tempfile
import zipfile
from unittest.mock import patch

import psycopg2
from lxml import etree

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.bedoo_invoice_xml_import.tools import server_config, ubl

NS = {
    'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
    'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
}
# Synthetic, checksum-valid Belgian numbers (97-modulus); they belong to nobody we know of.
VAT_OWN = 'BE0345678997'
VAT_SUPPLIER = 'BE0456789133'
VAT_THIRD = 'BE0567891250'
VAT_CUSTOMER = 'BE0678912304'
TINY_PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


def _address(**values):
    return {'street': 'Voorbeeldstraat 1', 'zip': '1000', 'city': 'Brussel', **values}


@tagged('post_install', '-at_install', 'bedoo')
class TestXmlImport(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    @AccountTestInvoicingCommon.setup_chart_template('be_comp')
    def setUpClass(cls):
        super().setUpClass()
        be = cls.env.ref('base.be')
        cls.company = cls.company_data['company']
        cls.company.write({'name': 'Example BV', 'vat': VAT_OWN, **_address(country_id=be.id)})
        cls.sale_journal = cls.company_data['default_journal_sale']
        cls.purchase_journal = cls.company_data['default_journal_purchase']

        # The same legal entity, invoicing from its previous system.
        cls.previous = cls.setup_other_company(name='Example BV (previous system)')['company']
        cls.previous.write({'vat': VAT_OWN, **_address(country_id=be.id)})
        cls.supplier_company = cls.setup_other_company(name='Example Supplier BV')['company']
        cls.supplier_company.write({'vat': VAT_SUPPLIER, **_address(country_id=be.id, city='Gent', zip='9000')})

        Partner = cls.env['res.partner']
        cls.customer = Partner.create(
            {'name': 'Example Customer BV', 'is_company': True, 'vat': VAT_CUSTOMER, **_address(country_id=be.id)}
        )
        cls.own_as_customer = Partner.create(
            {
                'name': 'Example BV',
                'is_company': True,
                'vat': VAT_OWN,
                'company_id': cls.supplier_company.id,
                **_address(country_id=be.id),
            }
        )
        cls.third = Partner.create(
            {
                'name': 'Example Third Party BV',
                'is_company': True,
                'vat': VAT_THIRD,
                'company_id': cls.supplier_company.id,
                **_address(country_id=be.id),
            }
        )

        # Customer documents issued by the previous system (we are the supplier).
        cls.s1 = cls._issue(cls.previous, cls.customer, 'out_invoice', 100.0, '2025-03-10')
        cls.s2 = cls._issue(cls.previous, cls.customer, 'out_invoice', 250.0, '2025-03-11')
        cls.sc1 = cls._issue(cls.previous, cls.customer, 'out_refund', 40.0, '2025-03-12')
        # Vendor documents addressed to us.
        cls.p1 = cls._issue(cls.supplier_company, cls.own_as_customer, 'out_invoice', 80.0, '2025-03-13')
        cls.pc1 = cls._issue(cls.supplier_company, cls.own_as_customer, 'out_refund', 20.0, '2025-03-14')
        # Not for us at all.
        cls.x1 = cls._issue(cls.supplier_company, cls.third, 'out_invoice', 60.0, '2025-03-15')

    @classmethod
    def _issue(cls, company, partner, move_type, amount, date):
        """Post an invoice in ``company`` and return (number, date, Peppol BIS 3 XML)."""
        tax = cls.env['account.chart.template'].with_company(company).ref('attn_VAT-OUT-21-L')
        move = (
            cls.env['account.move']
            .with_company(company)
            .create(
                {
                    'move_type': move_type,
                    'partner_id': partner.id,
                    'invoice_date': date,
                    'invoice_line_ids': [
                        Command.create(
                            {
                                'name': 'Consulting',
                                'quantity': 1,
                                'price_unit': amount,
                                'tax_ids': [Command.set(tax.ids)],
                            }
                        )
                    ],
                }
            )
        )
        move.action_post()
        xml, errors = cls.env['account.edi.xml.ubl_bis3'].with_company(company)._export_invoice(move)
        assert not errors, errors
        return {'name': move.name, 'date': date, 'xml': xml, 'total': move.amount_total}

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _zip(files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        return buffer.getvalue()

    def _export_zip(self, *extra):
        files = {
            'export/sales/s1.xml': self.s1['xml'],
            'export/sales/s2.xml': self.s2['xml'],
            'export/sales/2025/sc1.xml': self.sc1['xml'],
            'export/purchases/p1.xml': self.p1['xml'],
            'export/purchases/pc1.xml': self.pc1['xml'],
            'export/purchases/p1.pdf': TINY_PDF,
        }
        files.update(dict(extra))
        return self._zip(files)

    def _import(self, *files, **options):
        return self.env['bedoo.xml.import.batch']._run_import(list(files), company=self.company, options=options)

    def _wizard_import(self, *files, **values):
        attachments = self.env['ir.attachment'].create(
            [{'name': name, 'raw': raw, 'mimetype': 'application/octet-stream'} for name, raw in files]
        )
        wizard = self.env['bedoo.xml.import.wizard'].create(
            {'attachment_ids': [Command.set(attachments.ids)], **values}
        )
        action = wizard.action_import()
        return self.env['bedoo.xml.import.batch'].browse(action['res_id'])

    @staticmethod
    def _edit(xml, **values):
        """Change top-level cbc fields (e.g. ID, IssueDate) of a UBL document."""
        tree = etree.fromstring(xml)
        for tag, value in values.items():
            tree.find(f'cbc:{tag}', NS).text = value
        return etree.tostring(tree, xml_declaration=True, encoding='UTF-8')

    def _line(self, batch, filename_end):
        line = batch.line_ids.filtered(lambda rec: rec.filename.endswith(filename_end))
        self.assertEqual(len(line), 1, f"no single report line for {filename_end}: {batch.line_ids.mapped('filename')}")
        return line

    def _keyed_moves(self):
        return self.env['account.move'].search(
            [('company_id', '=', self.company.id), ('ubl_document_key', '!=', False)]
        )

    # ------------------------------------------------------------------ tests

    def test_zip_mixed_sales_and_purchases(self):
        """A zip with sales and purchase documents in sub-folders lands in the right journals.

        Catches: wrong direction detection (company as supplier vs customer), sales booked in the
        company's own sales journal or renumbered, vendor bills posted instead of draft, the
        original XML not kept, and the company's own sales sequence being consumed or gapped.
        """
        own_before = self.init_invoice('out_invoice', partner=self.customer, amounts=[10.0], post=True)
        batch = self._wizard_import(('export.zip', self._export_zip()))

        self.assertEqual(batch.imported_count, 5, batch.line_ids.mapped('message'))
        self.assertEqual((batch.duplicate_count, batch.failed_count), (0, 0))
        self.assertIn('export.zip/export/purchases/p1.pdf', batch.ignored_files)

        imported_journal = self.company._bedoo_xml_import_sale_journal(create=False)
        self.assertTrue(imported_journal.keep_original_number)
        self.assertNotEqual(imported_journal, self.sale_journal)
        for doc, filename, move_type in (
            (self.s1, 's1.xml', 'out_invoice'),
            (self.s2, 's2.xml', 'out_invoice'),
            (self.sc1, 'sc1.xml', 'out_refund'),
        ):
            move = self._line(batch, filename).move_id
            self.assertRecordValues(
                move,
                [
                    {
                        'journal_id': imported_journal.id,
                        'move_type': move_type,
                        'name': doc['name'],
                        'state': 'posted',
                        'partner_id': self.customer.id,
                        'amount_total': doc['total'],
                    }
                ],
            )
            self.assertTrue(move.ubl_cii_xml_id, "original XML not kept on the customer invoice")
            self.assertEqual(move.ubl_cii_xml_id.raw.content, doc['xml'])
        for doc, filename, move_type in ((self.p1, 'p1.xml', 'in_invoice'), (self.pc1, 'pc1.xml', 'in_refund')):
            move = self._line(batch, filename).move_id
            self.assertRecordValues(
                move,
                [
                    {
                        'journal_id': self.purchase_journal.id,
                        'move_type': move_type,
                        'ref': doc['name'],
                        'state': 'draft',
                        'amount_total': doc['total'],
                    }
                ],
            )
            self.assertEqual(move.partner_id.vat, VAT_SUPPLIER)
            self.assertTrue(move.ubl_cii_xml_id, "original XML not kept on the vendor bill")

        # The company's own sales journal: untouched, and the next number follows on directly.
        self.assertFalse(
            self.env['account.move'].search_count(
                [('journal_id', '=', self.sale_journal.id), ('id', '>', own_before.id)]
            )
        )
        own_after = self.init_invoice('out_invoice', partner=self.customer, amounts=[10.0], post=True)
        self.assertEqual(own_after.sequence_prefix, own_before.sequence_prefix)
        self.assertEqual(own_after.sequence_number, own_before.sequence_number + 1)

    def test_reimport_same_zip_creates_nothing(self):
        """Importing the same export twice books nothing new; every document links to its first entry.

        Catches a broken duplicate lookup (re-imports during the parallel run would double the
        books) and missing links in the report.
        """
        first = self._import(('export.zip', self._export_zip()))
        moves_before = self.env['account.move'].search_count([])
        second = self._import(('export.zip', self._export_zip()))

        self.assertEqual(self.env['account.move'].search_count([]), moves_before)
        self.assertEqual((second.imported_count, second.duplicate_count, second.failed_count), (0, 5, 0))
        for line in second.line_ids:
            original = first.line_ids.filtered(lambda rec, line=line: rec.filename == line.filename)
            self.assertEqual(line.move_id, original.move_id)
            self.assertEqual(line.document_key, original.document_key)

    def test_journal_upload_after_bulk_import_is_refused(self):
        """The same vendor bill uploaded in the purchase journal dashboard after a bulk import is refused.

        Catches a dedup that only works inside the bulk wizard: Odoo's own UBL paths (dashboard
        upload, e-mail alias, Peppol reception) must hit the same key.
        """
        batch = self._import(('p1.xml', self.p1['xml']))
        bill = batch.line_ids.move_id
        attachment = self.env['ir.attachment'].create(
            {'name': 'p1.xml', 'raw': self.p1['xml'], 'mimetype': 'application/xml'}
        )
        uploaded = self.purchase_journal._create_document_from_attachment(attachment.ids)

        self.assertFalse(uploaded.invoice_line_ids, "the duplicate was decoded")
        self.assertFalse(uploaded.ubl_document_key)
        self.assertIn(bill.display_name, ' '.join(uploaded.message_ids.mapped('body')))
        self.assertEqual(self._keyed_moves(), bill)

    def test_bulk_import_after_journal_upload_is_skipped(self):
        """A vendor bill that arrived through Odoo's own UBL path gets the key, so bulk import skips it.

        Catches the hook not stamping the key outside the wizard (Peppol reception after the
        cut-over plus an overlapping file export would then be booked twice).
        """
        attachment = self.env['ir.attachment'].create(
            {'name': 'p1.xml', 'raw': self.p1['xml'], 'mimetype': 'application/xml'}
        )
        uploaded = self.purchase_journal._create_document_from_attachment(attachment.ids)
        self.assertTrue(uploaded.invoice_line_ids)
        self.assertEqual(uploaded.ubl_document_key, f"in|{VAT_SUPPLIER}|{self.p1['name']}|{self.p1['date']}|invoice")

        batch = self._import(('p1.xml', self.p1['xml']))
        self.assertEqual(batch.line_ids.state, 'duplicate')
        self.assertEqual(batch.line_ids.move_id, uploaded)

    def test_upload_in_imported_sales_journal_keeps_number(self):
        """An XML dropped on the "Sales – imported" journal dashboard keeps its original number too.

        Catches the original number being applied only by the wizard: other paths into that
        journal would otherwise take a number from its own sequence on posting.
        """
        journal = self.company._bedoo_xml_import_sale_journal()
        attachment = self.env['ir.attachment'].create(
            {'name': 's1.xml', 'raw': self.s1['xml'], 'mimetype': 'application/xml'}
        )
        move = journal._create_document_from_attachment(attachment.ids)
        self.assertRecordValues(move, [{'name': self.s1['name'], 'ref': False, 'move_type': 'out_invoice'}])
        self.assertEqual(move.ubl_cii_xml_id.raw.content, self.s1['xml'])
        move.action_post()
        self.assertEqual(move.name, self.s1['name'])

    def test_credit_note_and_invoice_with_same_number_are_distinct(self):
        """An invoice and a credit note with the same number and date are two documents.

        Catches a key without the document type, which would silently drop the credit note.
        """
        credit_note = self._edit(self.pc1['xml'], ID=self.p1['name'], IssueDate=self.p1['date'])
        batch = self._import(('p1.xml', self.p1['xml']), ('pc1.xml', credit_note))

        self.assertEqual(batch.imported_count, 2, batch.line_ids.mapped('message'))
        bill, refund = self._line(batch, 'p1.xml').move_id, self._line(batch, 'pc1.xml').move_id
        self.assertEqual((bill.move_type, refund.move_type), ('in_invoice', 'in_refund'))
        self.assertNotEqual(bill.ubl_document_key, refund.ubl_document_key)

    def test_sales_credit_note_reusing_an_invoice_number(self):
        """A customer credit note numbered like an invoice is imported but cannot share its journal.

        Catches a crash on Odoo's unique (name, journal) index for posted entries: the document is
        kept in draft with a clear note, and goes through when a separate credit note journal is used.
        """
        credit_note = self._edit(self.sc1['xml'], ID=self.s1['name'])
        batch = self._import(('s1.xml', self.s1['xml']), ('sc1.xml', credit_note))
        line = self._line(batch, 'sc1.xml')
        self.assertEqual(line.state, 'imported')
        self.assertEqual(line.move_id.state, 'draft')
        self.assertIn('separate journals', line.message)

        line.move_id.unlink()
        refund_journal = self.company._bedoo_xml_import_sale_journal().copy(
            {'name': 'Credit notes – imported', 'code': 'CIMP'}
        )
        batch = self._import(('sc1.xml', credit_note), sale_refund_journal=refund_journal)
        self.assertRecordValues(
            batch.line_ids.move_id, [{'journal_id': refund_journal.id, 'name': self.s1['name'], 'state': 'posted'}]
        )

    def test_original_number_from_another_year_is_kept(self):
        """An original number whose year part does not match the invoice date is kept as is.

        Catches Odoo's sequence/date checks renumbering or refusing documents of the other system:
        `_compute_name` clears such a name when the date of a draft changes, and the date/sequence
        constraint refuses it on posted entries.
        """
        xml = self._edit(self.s1['xml'], ID='FAC/2024/0099')
        move = self._import(('s1.xml', xml), post_sales=False).line_ids.move_id
        self.assertRecordValues(move, [{'name': 'FAC/2024/0099', 'state': 'draft'}])
        move.invoice_date = '2025-03-20'
        self.assertEqual(move.name, 'FAC/2024/0099')
        move.action_post()
        self.assertRecordValues(move, [{'name': 'FAC/2024/0099', 'state': 'posted'}])
        move._constrains_date_sequence()

    def test_ungroup_lines_redecodes_own_file(self):
        """Odoo's "ungroup lines" re-decodes the bill's own XML; the bill must not count as its own duplicate.

        Catches a duplicate lookup that does not exclude the entry being decoded.
        """
        bill = self._import(('p1.xml', self.p1['xml'])).line_ids.move_id
        key = bill.ubl_document_key
        bill.has_grouped_lines = True
        bill._ungroup_lines()
        self.assertTrue(bill.invoice_line_ids)
        self.assertFalse(bill.has_grouped_lines)
        self.assertEqual(bill.ubl_document_key, key)

    def test_document_not_for_this_company_fails(self):
        """A document where the company is neither supplier nor customer is refused with the parties named.

        Catches documents of another company (a shared export, a wrong file) being booked here.
        """
        batch = self._import(('x1.xml', self.x1['xml']))
        self.assertEqual(batch.line_ids.state, 'failed')
        self.assertIn('Not for this company', batch.line_ids.message)
        self.assertIn(VAT_THIRD, batch.line_ids.message)
        self.assertFalse(self._keyed_moves())

    def test_malformed_file_fails_others_still_imported(self):
        """A broken file fails on its own line; the rest of the zip is imported.

        Catches one bad file aborting the whole batch (or leaving empty draft entries behind).
        """
        moves_before = self.env['account.move'].search_count([])
        batch = self._import(
            (
                'export.zip',
                self._zip(
                    {
                        'broken.xml': b'<Invoice><cbc:ID>unclosed',
                        'order.xml': b'<?xml version="1.0"?><Order xmlns="urn:example"/>',
                        'p1.xml': self.p1['xml'],
                    }
                ),
            ),
            ('not-a-zip.zip', b'PK\x03\x04garbage'),
        )
        self.assertEqual(self._line(batch, 'broken.xml').state, 'failed')
        self.assertIn('well-formed', self._line(batch, 'broken.xml').message)
        self.assertEqual(self._line(batch, 'order.xml').state, 'failed')
        self.assertEqual(self._line(batch, 'p1.xml').state, 'imported')
        self.assertEqual(self.env['account.move'].search_count([]), moves_before + 1)

    def test_embedded_pdf_is_attached(self):
        """The PDF embedded in the UBL (AdditionalDocumentReference) is attached to the bill.

        Catches the embedded PDF being dropped (it is the human-readable original for the archive).
        """
        tree = etree.fromstring(self.p1['xml'])
        for node in tree.findall('cac:AdditionalDocumentReference', NS):
            tree.remove(node)
        reference = etree.Element(f'{{{NS["cac"]}}}AdditionalDocumentReference')
        etree.SubElement(reference, f'{{{NS["cbc"]}}}ID').text = 'p1-original.pdf'
        attachment = etree.SubElement(reference, f'{{{NS["cac"]}}}Attachment')
        binary = etree.SubElement(
            attachment, f'{{{NS["cbc"]}}}EmbeddedDocumentBinaryObject', mimeCode='application/pdf', filename='p1.pdf'
        )
        binary.text = base64.b64encode(TINY_PDF).decode()
        tree.find('cac:AccountingSupplierParty', NS).addprevious(reference)
        xml = etree.tostring(tree, xml_declaration=True, encoding='UTF-8')

        bill = self._import(('p1.xml', xml)).line_ids.move_id
        pdfs = self.env['ir.attachment'].search(
            [('res_model', '=', 'account.move'), ('res_id', '=', bill.id), ('mimetype', '=', 'application/pdf')]
        )
        self.assertEqual(pdfs.mapped('name'), ['p1-original.pdf'])
        self.assertEqual(pdfs.raw.content, TINY_PDF)
        self.assertEqual(bill.message_main_attachment_id, pdfs)

    def test_moves_without_ubl_are_not_constrained(self):
        """Entries not created from a UBL file get no key and are never blocked by the constraint.

        Catches a NOT NULL default or an index that would block manual bills with the same reference.
        """
        bills = self.env['account.move']
        for _i in range(2):
            bill = self.init_invoice('in_invoice', amounts=[50.0], invoice_date='2025-03-01')
            bill.ref = 'SAME-REF'
            bill.action_post()
            bills |= bill
        self.assertEqual(bills.mapped('state'), ['posted', 'posted'])
        self.assertEqual(bills.mapped('ubl_document_key'), [False, False])

    def test_database_rejects_a_second_move_with_the_same_key(self):
        """The unique index is the last line of defence, below every Python check.

        Catches a missing or mis-scoped (company_id, ubl_document_key) unique index.
        """
        first = self.init_invoice('in_invoice', amounts=[10.0])
        second = self.init_invoice('in_invoice', amounts=[10.0])
        other_company_move = self.init_invoice('in_invoice', amounts=[10.0], company=self.supplier_company)
        first.ubl_document_key = 'in|BE0456789133|X|2025-01-01|invoice'
        other_company_move.ubl_document_key = first.ubl_document_key
        self.env.flush_all()
        with self.assertRaises(psycopg2.IntegrityError), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            second.ubl_document_key = first.ubl_document_key
            self.env.flush_all()

    def test_cancelled_duplicate_blocks_until_released(self):
        """A cancelled entry still blocks its document; an accountant can release it explicitly.

        Catches silent re-booking of a cancelled document (cancelling is not proof the document
        is void) and a release that does not work.
        """
        bill = self._import(('p1.xml', self.p1['xml'])).line_ids.move_id
        bill.button_cancel()
        self.assertEqual(self._import(('p1.xml', self.p1['xml'])).line_ids.state, 'duplicate')

        bill.action_bedoo_release_document_key()
        batch = self._import(('p1.xml', self.p1['xml']))
        self.assertEqual(batch.line_ids.state, 'imported')
        self.assertNotEqual(batch.line_ids.move_id, bill)

    def test_document_key_parts(self):
        """The key is direction|supplier|number|date|type, with VAT, KBO and Peppol IDs unified.

        Catches identifier normalisation drifting apart between sources (e.g. 0208 endpoint vs VAT).
        """
        tree = etree.fromstring(self.p1['xml'])
        self.assertEqual(ubl.document_key(tree, 'in'), f"in|{VAT_SUPPLIER}|{self.p1['name']}|{self.p1['date']}|invoice")
        for value, scheme in (
            ('0456789133', '0208'),
            ('BE0456789133', '9925'),
            ('BE 0456.789.133', None),
            # Legacy e-FFF schemes, as exported by Billtobox
            ('BE0456789133', 'BE:VAT'),
            ('0456789133', 'BE:VAT'),
            ('0456789133', 'BE:CBE'),
        ):
            self.assertEqual(ubl.canonical_identifier(value, scheme), VAT_SUPPLIER)
        self.assertEqual(ubl.canonical_identifier('DE123456789', 'DE:VAT'), 'DE123456789')
        self.assertEqual(ubl.canonical_identifier('123456789', 'DE:FOO'), 'DE:FOO:123456789')
        self.assertEqual(ubl.canonical_identifier('5412345000013', '0088'), '0088:5412345000013')
        with self.assertRaisesRegex(ValueError, 'IssueDate'):
            ubl.document_key(etree.fromstring(self._edit(self.p1['xml'], IssueDate='')), 'in')

    def test_swiss_vat_without_suffix(self):
        """A Swiss VAT number given as a bare UID gets the MWST suffix, and then passes Odoo's check.

        Catches Swiss suppliers (e.g. Akamai in Billtobox exports, CH:VAT "CHE115356067") being
        created without their VAT number, because Odoo's Swiss check requires the suffix.
        """
        for value in ('CHE-115356067', 'CHE115356067', 'che-115.356.067'):
            fixed = ubl.swiss_vat_with_suffix(value)
            self.assertEqual(fixed, 'CHE115356067MWST')
            vat, _country = self.env['res.partner']._run_vat_checks(self.env.ref('base.ch'), fixed, validation='error')
            self.assertEqual(vat, 'CHE-115.356.067 MWST')
        for value in ('CHE-115.356.067 MWST', 'CHE115356067TVA', 'BE0456789133', '', None):
            self.assertEqual(ubl.swiss_vat_with_suffix(value), value)

    def test_document_key_supplier_without_identifier(self):
        """A supplier with no VAT, endpoint or registration is keyed by name, without the country.

        Catches Billtobox exports of toll, restaurant and non-EU receipts being refused, and the
        name fallback leaking into documents that do carry a real identifier.
        """
        tree = etree.fromstring(self.p1['xml'])
        party = tree.find('./{*}AccountingSupplierParty/{*}Party')
        for path in ('./{*}EndpointID', './{*}PartyTaxScheme/{*}CompanyID', './{*}PartyLegalEntity/{*}CompanyID'):
            for node in party.findall(path):
                node.getparent().remove(node)
        for node in party.findall('./{*}PartyIdentification/{*}ID'):
            node.text = None
        names = party.findall('./{*}PartyLegalEntity/{*}RegistrationName') + party.findall('./{*}PartyName/{*}Name')
        for node in names:
            node.text = 'Société Générale, S.A.'
        key = f"in|NAME:SOCIETEGENERALESA|{self.p1['name']}|{self.p1['date']}|invoice"
        self.assertEqual(ubl.document_key(tree, 'in'), key)
        for node in party.findall('./{*}PostalAddress/{*}Country/{*}IdentificationCode'):
            node.text = 'US' if node.text != 'US' else 'BE'
        self.assertEqual(ubl.document_key(tree, 'in'), key, "a corrected country must not change the key")
        for node in names:
            node.text = ' '
        with self.assertRaisesRegex(ValueError, 'supplier VAT number, endpoint or name'):
            ubl.document_key(tree, 'in')
        self.assertFalse(ubl.document_key(etree.fromstring(self.p1['xml']), 'in').split('|')[1].startswith('NAME:'))

    def _server_root(self, root):
        """Pretend the Odoo config file has ``[bedoo] xml_import_root = <root>`` (None: absent)."""
        values = {'xml_import_root': root}
        self.startPatcher(patch.object(server_config, 'get', side_effect=values.get))

    @staticmethod
    def _write_files(folder, files):
        os.makedirs(folder, exist_ok=True)
        for name, content in files:
            with open(os.path.join(folder, name), 'wb') as handle:
                handle.write(content)

    def test_server_folder_is_polled(self):
        """The folder cron imports *.xml/*.zip and moves each file to done/ or failed/.

        Catches files left in place (imported again every hour) or a failed file hidden in done/.
        """
        with tempfile.TemporaryDirectory() as root:
            self._server_root(root)
            folder = os.path.join(root, 'example')
            self._write_files(folder, (('p1.xml', self.p1['xml']), ('x1.xml', self.x1['xml']), ('notes.txt', b'x')))
            self.company.sudo().write({'xml_import_folder_enabled': True, 'xml_import_folder': folder})
            self.env['bedoo.xml.import.batch']._cron_import_folders()

            self.assertEqual(sorted(os.listdir(folder)), ['done', 'failed', 'notes.txt'])
            self.assertEqual(os.listdir(os.path.join(folder, 'done')), ['p1.xml'])
            self.assertEqual(os.listdir(os.path.join(folder, 'failed')), ['x1.xml'])
        batches = self.env['bedoo.xml.import.batch'].search([('source', '=', 'folder')])
        self.assertEqual(sorted(batches.line_ids.mapped('state')), ['failed', 'imported'])

    def test_server_folder_without_root_does_nothing(self):
        """Without ``[bedoo] xml_import_root`` in the server config, folder polling is off, silently.

        Catches a company setting alone (which travels with a database copy) being enough to make
        the server read and move files, and an hourly warning per company when polling is off.
        """
        self._server_root(None)
        with tempfile.TemporaryDirectory() as folder:
            self._write_files(folder, (('p1.xml', self.p1['xml']),))
            self.company.sudo().write({'xml_import_folder_enabled': True, 'xml_import_folder': folder})
            self.assertIn('disabled', self.company.sudo().xml_import_root_note)
            with self.assertNoLogs('odoo.addons.bedoo_invoice_xml_import.models.xml_import_batch', 'WARNING'):
                self.env['bedoo.xml.import.batch']._cron_import_folders()
            self.assertEqual(os.listdir(folder), ['p1.xml'])
        self.assertFalse(self.env['bedoo.xml.import.batch'].search([('source', '=', 'folder')]))

    def test_server_folder_outside_root_is_refused(self):
        """A folder outside the import root is refused on save and again by the cron.

        Catches escapes through an absolute path, ``..``, a symlinked folder or a symlinked
        done/ directory, and a cron that trusts a value written behind the constraint's back.
        """
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            self._server_root(root)
            self._write_files(outside, (('p1.xml', self.p1['xml']),))
            os.symlink(outside, os.path.join(root, 'link'))
            company = self.company.sudo()
            for folder in (outside, os.path.join(root, '..', os.path.basename(outside)), os.path.join(root, 'link')):
                with self.subTest(folder=folder), self.assertRaises(ValidationError):
                    company.write({'xml_import_folder_enabled': True, 'xml_import_folder': folder})

            # Written behind the constraint's back (e.g. before the root was configured).
            self.env.cr.execute(
                "UPDATE res_company SET xml_import_folder_enabled = TRUE, xml_import_folder = %s WHERE id = %s",
                [os.path.join(root, 'link'), company.id],
            )
            company.invalidate_recordset(['xml_import_folder', 'xml_import_folder_enabled'])
            self.assertIsNone(company._bedoo_xml_import_folder_path())
            # A folder inside the root whose done/ points outside it.
            inside = os.path.join(root, 'other')
            self._write_files(inside, (('p1.xml', self.p1['xml']),))
            os.symlink(outside, os.path.join(inside, 'done'))
            other = self.supplier_company.sudo()
            other.write({'xml_import_folder_enabled': True, 'xml_import_folder': inside})

            with mute_logger('odoo.addons.bedoo_invoice_xml_import.models.xml_import_batch'):
                self.env['bedoo.xml.import.batch']._cron_import_folders()
            self.assertEqual(os.listdir(outside), ['p1.xml'])
            self.assertEqual(sorted(os.listdir(inside)), ['done', 'p1.xml'])
        self.assertFalse(self.env['bedoo.xml.import.batch'].search([('source', '=', 'folder')]))
