from odoo import models


class McpServer(models.Model):
    _inherit = 'mcp.server'

    def _oauth_allows(self, user):
        """mcp_ro and mcp_rw pass: an OAuth connection belongs to mcp_ro, and the person
        behind it is checked instead (``mcp.oauth.token._authenticate``).

        A person must hold every group of mcp_ro, on top of the server's own list: the AI
        acts as mcp_ro, and must not read more than the person who connects it could.
        """
        ro, rw = self.env['res.users']._bedoo_mcp_users()
        if user in (ro | rw):
            return True
        if not super()._oauth_allows(user):
            return False
        missing = ro.all_group_ids - user.sudo().all_group_ids
        return bool(ro) and not missing
