from odoo import fields, models

SOURCES = [('file', 'File import (CODA)'), ('online', 'Online feed (Ponto)')]


class BedooBankDedupAlias(models.Model):
    """The import id of a transaction recognised as a duplicate of an existing line.

    The other source delivered the same bank transaction under another id. The
    alias keeps a later import of that id (a re-imported CODA file, a repeated
    Ponto pull) from booking it again.
    """

    _name = 'bedoo.bank.dedup.alias'
    _description = 'Import id of a duplicate bank transaction'
    _order = 'id desc'
    _rec_name = 'unique_import_id'

    line_id = fields.Many2one(
        'account.bank.statement.line',
        string='Statement line',
        required=True,
        ondelete='cascade',
        index=True,
        help='The line that was kept; the alias points at it.',
    )
    unique_import_id = fields.Char(string='Import ID', required=True, index=True)
    source = fields.Selection(SOURCES, required=True)
    journal_id = fields.Many2one(related='line_id.journal_id', store=True)
    company_id = fields.Many2one(related='line_id.company_id', store=True)

    _unique_import_id = models.Constraint(
        'unique(unique_import_id)',
        'An import id can be the alias of one statement line only.',
    )
