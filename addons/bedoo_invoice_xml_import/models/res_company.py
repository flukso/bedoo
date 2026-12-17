from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.bedoo_invoice_xml_import.tools import server_config, ubl

IMPORT_JOURNAL_CODE = 'SIMP'


class ResCompany(models.Model):
    _inherit = 'res.company'

    xml_import_folder_enabled = fields.Boolean(
        string="Poll a server folder for XML invoices",
        groups='base.group_system',
    )
    xml_import_folder = fields.Char(
        string="XML import folder",
        groups='base.group_system',
        help="Absolute path of a folder on the Odoo server. A scheduled action imports every *.xml "
        "and *.zip file in it, then moves the file to done/ or failed/ inside that folder. It must "
        "lie inside the server's [bedoo] xml_import_root.",
    )
    xml_import_root_note = fields.Char(compute='_compute_xml_import_root_note', groups='base.group_system')

    def _compute_xml_import_root_note(self):
        root = server_config.xml_import_root()
        note = (
            _("Folders must lie inside %s.", root)
            if root
            else _("Folder polling is disabled: this server has no [bedoo] xml_import_root configured.")
        )
        for company in self:
            company.xml_import_root_note = note

    @api.constrains('xml_import_folder', 'xml_import_folder_enabled')
    def _check_xml_import_folder(self):
        root = server_config.xml_import_root()
        if not root:
            return  # polling is disabled server-side; the cron does nothing
        for company in self.sudo():
            if company.xml_import_folder and not server_config.resolve_inside_root(company.xml_import_folder, root):
                raise ValidationError(
                    _(
                        "The XML import folder %(folder)s is not inside the server's import root %(root)s.",
                        folder=company.xml_import_folder,
                        root=root,
                    )
                )

    def _bedoo_xml_import_folder_path(self):
        """The company's polling folder, resolved and confined to the server root; None if not allowed."""
        self.ensure_one()
        company = self.sudo()
        if not company.xml_import_folder_enabled:
            return None
        return server_config.resolve_inside_root(company.xml_import_folder, server_config.xml_import_root())

    def _bedoo_xml_import_identifiers(self):
        """Canonical identifiers by which UBL documents can name this company."""
        self.ensure_one()
        partner = self.partner_id
        identifiers = {ubl.canonical_identifier(self.vat)}
        for key, value in (partner.additional_identifiers or {}).items():
            identifiers.add(ubl.canonical_identifier(value, '0208' if key == 'BE_EN' else None))
        if partner.routing_scheme and partner.routing_endpoint:
            identifiers.add(ubl.canonical_identifier(partner.routing_endpoint, partner.routing_scheme))
        identifiers.discard(None)
        return identifiers

    def _bedoo_xml_import_sale_journal(self, create=True):
        """The company's "keep original number" sales journal, created on first use."""
        self.ensure_one()
        Journal = self.env['account.journal'].with_company(self)
        journal = Journal.search(
            [*Journal._check_company_domain(self), ('type', '=', 'sale'), ('keep_original_number', '=', True)],
            order='sequence, id',
            limit=1,
        )
        if journal or not create:
            return journal
        code, suffix = IMPORT_JOURNAL_CODE, 1
        while Journal.with_context(active_test=False).search_count(
            [('company_id', '=', self.id), ('code', '=', code)], limit=1
        ):
            suffix += 1
            code = f'{IMPORT_JOURNAL_CODE[:4]}{suffix}'
        return (
            Journal.sudo()
            .create(
                {
                    'name': _("Sales – imported"),
                    'code': code,
                    'type': 'sale',
                    'company_id': self.id,
                    'keep_original_number': True,
                    'refund_sequence': False,
                    'restrict_mode_hash_table': False,
                    'sequence': 99,
                }
            )
            .sudo(False)
        )
