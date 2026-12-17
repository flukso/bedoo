from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .common import RW_MAX_DAYS

# Slack on the longest rw expiry, for the time between computing it and checking it.
RW_EXPIRY_SLACK = timedelta(hours=1)


class McpServerKey(models.Model):
    _inherit = 'mcp.server.key'

    user_id = fields.Many2one(default=lambda self: self.env['res.users']._bedoo_mcp_users()[0])

    @api.constrains('user_id', 'bedoo_scope', 'expiration_date')
    def _check_bedoo_owner(self):
        """A key belongs to mcp_ro (scope ro) or to mcp_rw (scope rw, expiring within
        RW_MAX_DAYS): never to an administrator or a person, whose rights it would carry."""
        ro, rw = self.env['res.users']._bedoo_mcp_users()
        latest = fields.Datetime.now() + timedelta(days=RW_MAX_DAYS) + RW_EXPIRY_SLACK
        for key in self.sudo():
            if key.bedoo_scope == 'ro' and (not ro or key.user_id != ro):
                raise ValidationError(
                    self.env._("A read-only MCP key belongs to the user 'MCP read-only' (mcp_ro), and to nobody else.")
                )
            if key.bedoo_scope == 'rw':
                if not rw or key.user_id != rw:
                    raise ValidationError(
                        self.env._(
                            "A read/write MCP key belongs to the user 'MCP read/write' (mcp_rw), and to nobody else."
                        )
                    )
                if not key.expiration_date or key.expiration_date > latest:
                    raise ValidationError(
                        self.env._(
                            "A read/write MCP key must expire within %(days)s days.",
                            days=RW_MAX_DAYS,
                        )
                    )
