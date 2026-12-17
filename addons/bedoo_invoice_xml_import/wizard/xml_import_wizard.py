from odoo import _, api, fields, models
from odoo.exceptions import UserError


class BedooXmlImportWizard(models.TransientModel):
    _name = 'bedoo.xml.import.wizard'
    _description = "Import UBL invoice XML files"

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    attachment_ids = fields.Many2many(
        'ir.attachment',
        string="Files",
        help="Peppol BIS 3 (UBL) XML files, or zip archives of them (sub-folders are read too).",
    )
    sale_journal_id = fields.Many2one(
        'account.journal',
        string="Customer invoices journal",
        domain="[('type', '=', 'sale'), ('keep_original_number', '=', True), ('company_id', '=', company_id)]",
        default=lambda self: self.env.company._bedoo_xml_import_sale_journal(create=False),
        help="Sales journal that keeps the original numbers. Created as \"Sales – imported\" if empty.",
    )
    sale_refund_journal_id = fields.Many2one(
        'account.journal',
        string="Customer credit notes journal",
        domain="[('type', '=', 'sale'), ('keep_original_number', '=', True), ('company_id', '=', company_id)]",
        help="Only needed when credit notes reuse invoice numbers. Defaults to the invoices journal.",
    )
    purchase_journal_id = fields.Many2one(
        'account.journal',
        string="Vendor bills journal",
        domain="[('type', '=', 'purchase'), ('company_id', '=', company_id)]",
        default=lambda self: self._default_purchase_journal(),
    )
    post_sales = fields.Boolean(
        string="Post customer documents",
        default=True,
        help="Customer invoices and credit notes were already issued by the other system; they are posted "
        "when the imported total matches the file. Vendor bills always stay in draft for review.",
    )

    @api.model
    def _default_purchase_journal(self):
        Journal = self.env['account.journal']
        return Journal.search([*Journal._check_company_domain(self.env.company), ('type', '=', 'purchase')], limit=1)

    def action_import(self):
        self.ensure_one()
        if not self.attachment_ids:
            raise UserError(_("Add at least one XML or zip file."))
        files = [(att.name, att.raw.content if att.raw else b'') for att in self.attachment_ids]
        batch = (
            self.env['bedoo.xml.import.batch']
            .with_company(self.company_id)
            ._run_import(
                files,
                company=self.company_id,
                options={
                    'sale_journal': self.sale_journal_id,
                    'sale_refund_journal': self.sale_refund_journal_id,
                    'purchase_journal': self.purchase_journal_id,
                    'post_sales': self.post_sales,
                },
            )
        )
        # The uploads were only carriers: each document has its own attachment on its entry.
        self.attachment_ids.sudo().unlink()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Import report"),
            'res_model': 'bedoo.xml.import.batch',
            'res_id': batch.id,
            'view_mode': 'form',
            'target': 'current',
        }
