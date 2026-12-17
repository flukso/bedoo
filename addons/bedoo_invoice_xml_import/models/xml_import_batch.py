import io
import logging
import os
import zipfile
from datetime import datetime

from odoo import _, api, fields, models, modules
from odoo.exceptions import UserError, ValidationError

from odoo.addons.bedoo_invoice_xml_import.tools import server_config, ubl

_logger = logging.getLogger(__name__)

# Defensive limits for uploaded and polled files (zip members are read in memory).
MAX_FILE_SIZE = 50 * 1024 * 1024
MAX_ZIP_MEMBERS = 10000
MAX_ZIP_MEMBER_SIZE = 25 * 1024 * 1024
MAX_ZIP_TOTAL_SIZE = 500 * 1024 * 1024


def _can_commit():
    return not modules.module.current_test


class BedooXmlImportBatch(models.Model):
    _name = 'bedoo.xml.import.batch'
    _description = "XML invoice import batch"
    _order = 'id desc'

    name = fields.Char(required=True, readonly=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    source = fields.Selection(
        [('upload', "Upload"), ('folder', "Server folder")],
        required=True,
        readonly=True,
        default='upload',
    )
    line_ids = fields.One2many('bedoo.xml.import.line', 'batch_id', readonly=True)
    imported_count = fields.Integer(compute='_compute_counts')
    duplicate_count = fields.Integer(compute='_compute_counts')
    failed_count = fields.Integer(compute='_compute_counts')
    ignored_files = fields.Text(readonly=True, help="Files in the upload that are not XML and were not read.")

    @api.depends('line_ids.state')
    def _compute_counts(self):
        for batch in self:
            states = batch.line_ids.mapped('state')
            batch.imported_count = states.count('imported')
            batch.duplicate_count = states.count('duplicate')
            batch.failed_count = states.count('failed')

    def action_open_moves(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Imported documents"),
            'res_model': 'account.move',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self.line_ids.filtered(lambda line: line.state == 'imported').move_id.ids)],
        }

    # -------------------------------------------------------------------------
    # File handling
    # -------------------------------------------------------------------------

    @api.model
    def _expand_files(self, files):
        """[(name, bytes)] with zips (and their sub-folders) flattened to their XML members.

        :return: ([(name, bytes)], [ignored names], [(name, reason)] for unreadable files)
        """
        documents, ignored, unreadable = [], [], []
        for name, raw in files:
            if len(raw) > MAX_FILE_SIZE:
                unreadable.append((name, _("file larger than %s MB", MAX_FILE_SIZE // (1024 * 1024))))
            elif zipfile.is_zipfile(io.BytesIO(raw)):
                self._expand_zip(name, raw, documents, ignored, unreadable)
            elif name.lower().endswith('.xml') or raw.lstrip()[:1] == b'<':
                documents.append((name, raw))
            else:
                ignored.append(name)
        return documents, ignored, unreadable

    @api.model
    def _expand_zip(self, name, raw, documents, ignored, unreadable):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                members = [info for info in archive.infolist() if not info.is_dir()]
                if len(members) > MAX_ZIP_MEMBERS:
                    unreadable.append((name, _("more than %s files in the archive", MAX_ZIP_MEMBERS)))
                    return
                total = 0
                for info in members:
                    member = f'{name}/{info.filename}'
                    basename = os.path.basename(info.filename)
                    if info.filename.startswith('__MACOSX/') or basename.startswith('.'):
                        continue
                    if not basename.lower().endswith('.xml'):
                        ignored.append(member)
                        continue
                    total += info.file_size
                    if info.file_size > MAX_ZIP_MEMBER_SIZE or total > MAX_ZIP_TOTAL_SIZE:
                        unreadable.append((member, _("file too large")))
                        continue
                    documents.append((member, archive.read(info)))
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, RuntimeError) as e:
            unreadable.append((name, _("unreadable zip archive: %s", e)))

    # -------------------------------------------------------------------------
    # Import
    # -------------------------------------------------------------------------

    @api.model
    def _run_import(self, files, company=None, source='upload', options=None):
        """Import [(name, bytes)] for ``company`` and return the batch with one line per document.

        ``options``: ``sale_journal`` / ``sale_refund_journal`` / ``purchase_journal`` (records,
        optional) and ``post_sales`` (default True).

        Odoo's decoder commits the cursor around each document outside tests (like every
        attachment import in Odoo), so a crash half-way keeps what was imported; running the same
        files again only skips them as duplicates.
        """
        company = company or self.env.company
        options = dict(options or {})
        options.setdefault('post_sales', True)
        if not options.get('sale_journal'):
            options['sale_journal'] = company._bedoo_xml_import_sale_journal()
        if not options.get('purchase_journal'):
            options['purchase_journal'] = (
                self.env['account.journal']
                .with_company(company)
                .search(
                    [*self.env['account.journal']._check_company_domain(company), ('type', '=', 'purchase')],
                    limit=1,
                )
            )
        self._check_journals(company, options)

        documents, ignored, unreadable = self._expand_files(files)
        batch = self.create(
            {
                'name': _("XML import %s", fields.Datetime.to_string(fields.Datetime.now())),
                'company_id': company.id,
                'source': source,
                'ignored_files': '\n'.join(ignored) or False,
            }
        )
        Line = self.env['bedoo.xml.import.line']
        for name, reason in unreadable:
            Line.create({'batch_id': batch.id, 'filename': name, 'state': 'failed', 'message': reason})
        for name, raw in documents:
            try:
                vals = batch._import_document(name, raw, options)
            except UserError as e:
                vals = {'state': 'failed', 'message': str(e)}
            Line.create({'batch_id': batch.id, 'filename': name, **vals})
        return batch

    @api.model
    def _check_journals(self, company, options):
        sale = options['sale_journal']
        refund = options.get('sale_refund_journal')
        purchase = options['purchase_journal']
        for journal in sale | (refund or sale):
            if journal.type != 'sale' or not journal.keep_original_number:
                raise ValidationError(
                    _("Journal %s must be a sales journal that keeps original numbers.", journal.display_name)
                )
        if not purchase or purchase.type != 'purchase':
            raise ValidationError(_("A purchase journal is required to import vendor bills."))
        if (sale | purchase | (refund or sale)).company_id - company:
            raise ValidationError(_("The import journals must belong to %s.", company.display_name))

    def _import_document(self, filename, raw, options):
        """Import one UBL file into self.company_id; return the values of its report line."""
        self.ensure_one()
        company = self.company_id
        Move = self.env['account.move'].with_company(company)

        tree = Move._get_xml_tree({'name': filename, 'raw': raw, 'mimetype': 'application/xml'})
        if tree is None:
            return {'state': 'failed', 'message': _("Not a well-formed XML file.")}
        if tree.tag.endswith('}AttachedDocument'):
            content, inner = Move._ubl_parse_attached_document(tree)
            if inner is not None:
                tree, raw = inner, content
        doc_type = ubl.document_type(tree)
        if not doc_type:
            return {'state': 'failed', 'message': _("Not a UBL Invoice or CreditNote document.")}

        own = company._bedoo_xml_import_identifiers()
        is_supplier = bool(own & set(ubl.party_identifiers(tree, 'AccountingSupplierParty')))
        is_customer = bool(own & set(ubl.party_identifiers(tree, 'AccountingCustomerParty')))
        if is_supplier == is_customer:
            if is_supplier:
                reason = _("The company is both the supplier and the customer of this document.")
            else:
                reason = _(
                    "Not for this company: supplier %(supplier)s, customer %(customer)s.",
                    supplier=ubl.party_label(tree, 'AccountingSupplierParty'),
                    customer=ubl.party_label(tree, 'AccountingCustomerParty'),
                )
            return {'state': 'failed', 'message': reason}
        direction = 'out' if is_supplier else 'in'
        number = ubl.document_number(tree)
        base_vals = {'direction': direction, 'document_number': number}

        try:
            key = ubl.document_key(tree, direction)
        except ValueError as e:
            return {**base_vals, 'state': 'failed', 'message': _("Cannot identify the document: %s", e)}
        base_vals['document_key'] = key
        if existing := Move._bedoo_find_by_document_key(company, key):
            return {
                **base_vals,
                'state': 'duplicate',
                'move_id': existing.id,
                'message': _("Already booked as %s.", existing.display_name),
            }

        if direction == 'out':
            journal = (doc_type == 'credit_note' and options.get('sale_refund_journal')) or options['sale_journal']
            move_type = 'out_refund' if doc_type == 'credit_note' else 'out_invoice'
        else:
            journal = options['purchase_journal']
            move_type = 'in_refund' if doc_type == 'credit_note' else 'in_invoice'

        move = Move.create(
            {
                **Move._create_records_from_attachments_default_create_values(),
                'journal_id': journal.id,
                'move_type': move_type,
            }
        )
        attachment = self.env['ir.attachment'].create(
            {
                'name': os.path.basename(filename) or 'document.xml',
                'raw': raw,
                'mimetype': 'application/xml',
                'res_model': 'account.move',
                'res_id': move.id,
            }
        )
        move.message_post(
            body=_("Imported from the XML file %(file)s (%(batch)s).", file=filename, batch=self.name),
            attachment_ids=attachment.ids,
        )
        files_data = Move._to_files_data(attachment)
        files_data.extend(Move._unwrap_attachments(files_data))
        if not move._extend_with_attachments(files_data, new=True):
            error = next((fd['bedoo_import_error'] for fd in files_data if fd.get('bedoo_import_error')), None)
            duplicate = next((fd['bedoo_duplicate_of'] for fd in files_data if fd.get('bedoo_duplicate_of')), None)
            move.with_context(force_delete=True).unlink()
            attachment.exists().unlink()
            if duplicate:
                return {**base_vals, 'state': 'duplicate', 'move_id': duplicate.id, 'message': error}
            return {**base_vals, 'state': 'failed', 'message': error or _("Odoo could not decode this document.")}

        # The decoder hook (account.move._bedoo_decode_with_document_key) has stamped the key and,
        # in the "keep original number" journal, set the original number and the UBL file.
        if direction == 'out':
            notes = self._post_sale(move, tree, number, options)
        else:
            notes = self._check_totals(move, tree)
        return {
            **base_vals,
            'state': 'imported',
            'move_id': move.id,
            'message': ' '.join(notes) or False,
        }

    def _check_totals(self, move, tree):
        total = tree.findtext('./{*}LegalMonetaryTotal/{*}TaxInclusiveAmount')
        try:
            total = abs(float(total))
        except (TypeError, ValueError):
            return [_("The file has no total amount to compare with.")]
        if move.currency_id.compare_amounts(move.amount_total, total):
            return [
                _(
                    "Total %(odoo)s differs from the file's total %(file)s: check the lines.",
                    odoo=move.amount_total,
                    file=total,
                )
            ]
        return []

    def _post_sale(self, move, tree, number, options):
        """Post an imported customer document when it is safe; otherwise say why it stays in draft."""
        notes = []
        total_notes = self._check_totals(move, tree)
        if total_notes:
            return [*total_notes, _("Left in draft.")]
        if not options.get('post_sales'):
            return notes
        taken = self.env['account.move'].search_count(
            [('journal_id', '=', move.journal_id.id), ('name', '=', number), ('state', '=', 'posted')], limit=1
        )
        if taken:
            return [
                _(
                    "Number %(number)s is already used by a posted entry in %(journal)s (an invoice and a credit "
                    "note with the same number need separate journals). Left in draft.",
                    number=number,
                    journal=move.journal_id.display_name,
                )
            ]
        try:
            with self.env.cr.savepoint():
                move.action_post()
        except (UserError, ValidationError) as e:
            return [_("Could not be posted, left in draft: %s", e)]
        return notes

    # -------------------------------------------------------------------------
    # Server folder (cron)
    # -------------------------------------------------------------------------

    @api.model
    def _cron_import_folders(self):
        """Poll the companies' folders, confined to the server's ``[bedoo] xml_import_root``.

        Without that server setting the cron does nothing, whatever the companies configured.
        """
        root = server_config.xml_import_root()
        if not root:
            return self.browse()
        batches = self.browse()
        companies = self.env['res.company'].sudo().search([('xml_import_folder_enabled', '=', True)])
        for company in companies:
            try:
                batches |= self.with_company(company)._import_folder(company)
            except Exception:
                _logger.exception("XML invoice import from the server folder of %s failed", company.name)
                if _can_commit():
                    self.env.cr.rollback()
        return batches

    @api.model
    def _import_folder(self, company):
        root = server_config.xml_import_root()
        folder = company._bedoo_xml_import_folder_path()
        if not folder or not os.path.isdir(folder):
            _logger.warning(
                "XML import folder of %s refused: not an existing folder inside the import root %s: %r",
                company.name,
                root,
                company.sudo().xml_import_folder,
            )
            return self.browse()
        targets = {}
        for target in ('done', 'failed'):
            # done/ and failed/ must stay inside the root too (e.g. not a symlink pointing elsewhere).
            targets[target] = server_config.resolve_inside_root(os.path.join(folder, target), root)
            if not targets[target]:
                _logger.warning("XML import folder of %s refused: %s/ leaves the import root", company.name, target)
                return self.browse()
        batches = self.browse()
        with os.scandir(folder) as entries:
            paths = sorted(
                entry.path
                for entry in entries
                if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(('.xml', '.zip'))
            )
        for path in paths:
            with open(path, 'rb') as handle:
                raw = handle.read(MAX_FILE_SIZE + 1)
            batch = self.with_company(company)._run_import(
                [(os.path.basename(path), raw)], company=company, source='folder'
            )
            batches |= batch
            if _can_commit():
                self.env.cr.commit()
            self._move_processed(targets['failed' if batch.failed_count else 'done'], path)
        return batches

    @api.model
    def _move_processed(self, target_dir, path):
        os.makedirs(target_dir, exist_ok=True)
        destination = os.path.join(target_dir, os.path.basename(path))
        if os.path.exists(destination):
            stem, ext = os.path.splitext(os.path.basename(path))
            destination = os.path.join(target_dir, f'{stem}-{datetime.now():%Y%m%d%H%M%S%f}{ext}')
        os.replace(path, destination)


class BedooXmlImportLine(models.Model):
    _name = 'bedoo.xml.import.line'
    _description = "XML invoice import result"
    _order = 'batch_id desc, id'

    batch_id = fields.Many2one('bedoo.xml.import.batch', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='batch_id.company_id', store=True)
    filename = fields.Char(required=True)
    state = fields.Selection(
        [('imported', "Imported"), ('duplicate', "Skipped: duplicate"), ('failed', "Failed")],
        required=True,
    )
    direction = fields.Selection([('out', "Customer document"), ('in', "Vendor document")])
    document_number = fields.Char()
    document_key = fields.Char()
    move_id = fields.Many2one(
        'account.move',
        string="Entry",
        ondelete='set null',
        help="The imported entry, or the existing entry this document duplicates.",
    )
    move_state = fields.Selection(related='move_id.state', string="Entry status")
    message = fields.Text()

    def action_open_move(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.move_id.id,
            'view_mode': 'form',
        }
