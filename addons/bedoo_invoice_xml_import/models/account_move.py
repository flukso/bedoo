import logging

import psycopg2

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.bedoo_invoice_xml_import.tools import ubl

_logger = logging.getLogger(__name__)


class AccountMove(models.Model):
    _inherit = 'account.move'

    ubl_document_key = fields.Char(
        string="UBL document key",
        copy=False,
        readonly=True,
        help="Identity of the UBL document this entry was created from: direction, supplier, number, "
        "issue date and document type. The same document can never be booked twice in a company.",
    )

    _ubl_document_key_uniq = models.UniqueIndex(
        "(company_id, ubl_document_key) WHERE ubl_document_key IS NOT NULL",
        "This UBL document has already been booked in this company.",
    )

    # -------------------------------------------------------------------------
    # Hard deduplication on every UBL import path
    # -------------------------------------------------------------------------

    def _get_edi_decoder(self, file_data, new=False):
        # EXTENDS account / account_edi_ubl_cii
        # Every UBL import (journal upload, e-mail alias, Peppol reception, our bulk import) selects
        # its decoder here, then calls it from `_extend_with_attachments`. Wrapping the decoder is
        # the one place where all of them pass.
        decoder_info = super()._get_edi_decoder(file_data, new=new)
        if (
            decoder_info
            and decoder_info.get('decoder')
            and not decoder_info.get('bedoo_keyed')
            and ubl.document_type(file_data.get('xml_tree')) is not None
        ):
            decoder = decoder_info['decoder']

            def keyed_decoder(invoice, file_data, new=False):
                return invoice._bedoo_decode_with_document_key(decoder, file_data, new)

            decoder_info = dict(decoder_info, decoder=keyed_decoder, bedoo_keyed=True)
        return decoder_info

    def _bedoo_ubl_direction(self):
        """'out' for a sales journal, 'in' for a purchase journal, None otherwise."""
        self.ensure_one()
        return {'sale': 'out', 'purchase': 'in'}.get(self.journal_id.type)

    @api.model
    def _bedoo_find_by_document_key(self, company, key, exclude=None):
        domain = [('company_id', '=', company.id), ('ubl_document_key', '=', key)]
        if exclude:
            domain.append(('id', 'not in', exclude.ids))
        return self.sudo().with_context(active_test=False).search(domain, limit=1)

    def _bedoo_decode_with_document_key(self, decoder, file_data, new=False):
        """Refuse a UBL document that is already booked, decode it, then stamp its key.

        Returns a reason string (Odoo then logs "not imported: <reason>" on the entry) instead of
        raising, so the refusal is clear and not logged as a crash.
        """
        self.ensure_one()
        direction = self._bedoo_ubl_direction()
        key = None
        if direction:
            try:
                key = ubl.document_key(file_data['xml_tree'], direction)
            except ValueError as e:
                # Not enough data to identify the document: import it without a key, as before.
                _logger.info("No UBL document key for %s: %s", file_data.get('name'), e)
        if key and (existing := self._bedoo_find_by_document_key(self.company_id, key, exclude=self)):
            reason = _(
                "this document is already booked as %(move)s (key %(key)s).",
                move=existing.display_name,
                key=key,
            )
            file_data['bedoo_duplicate_of'] = existing
            file_data['bedoo_import_error'] = reason
            return reason
        try:
            reason = decoder(self, file_data, new)
        except Exception as e:
            file_data['bedoo_import_error'] = str(e) or e.__class__.__name__
            raise
        if reason:
            file_data['bedoo_import_error'] = reason
            return reason
        if key and self.ubl_document_key != key:
            try:
                with self.env.cr.savepoint():
                    self.ubl_document_key = key
                    self.flush_recordset(['ubl_document_key'])
            except psycopg2.IntegrityError as e:
                # Lost a race with a concurrent import of the same document.
                raise UserError(_("This UBL document has already been booked (key %s).", key)) from e
        file_data['bedoo_document_key'] = key
        if self._bedoo_keeps_original_number():
            self._bedoo_keep_original_number(file_data)
        return None

    def _bedoo_keep_original_number(self, file_data):
        """In a "keep original number" journal the entry takes the document's own number (cbc:ID)
        and keeps the original XML as its UBL file, whichever path imported it."""
        number = ubl.document_number(file_data['xml_tree'])
        if not number or self.state != 'draft':
            return
        if self.ref == number:
            self.ref = False
        self.name = number
        if (attachment := file_data.get('attachment')) and not self.ubl_cii_xml_id:
            attachment.write({'res_field': 'ubl_cii_xml_file', 'res_model': self._name, 'res_id': self.id})
            self.invalidate_recordset(['ubl_cii_xml_file', 'ubl_cii_xml_id'])

    # -------------------------------------------------------------------------
    # Original numbers in "keep original number" journals
    # -------------------------------------------------------------------------

    def _bedoo_keeps_original_number(self):
        return self.journal_id.keep_original_number

    def _sequence_matches_date(self):
        # EXTENDS sequence.mixin: an imported number belongs to another system's sequence. Without
        # this, `_compute_name` clears an original number whose year-like part does not match the
        # date of a draft, and `_constrains_date_sequence` refuses it once posted.
        if self._bedoo_keeps_original_number():
            return True
        return super()._sequence_matches_date()

    # -------------------------------------------------------------------------
    # Actions
    # -------------------------------------------------------------------------

    def action_bedoo_release_document_key(self):
        """Let a cancelled document be imported again by forgetting its UBL key."""
        if not self.env.user.has_group('account.group_account_manager'):
            raise UserError(_("Only an accounting administrator can release a UBL document key."))
        for move in self:
            if move.state != 'cancel':
                raise UserError(_("Only cancelled entries can release their UBL document key (%s).", move.display_name))
            if move.ubl_document_key:
                move._message_log(body=_("UBL document key %s released for re-import.", move.ubl_document_key))
                move.ubl_document_key = False
        return True
