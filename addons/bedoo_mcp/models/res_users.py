from odoo import api, models

from .common import USER_RO_XMLID, USER_RW_XMLID


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.model
    def _bedoo_mcp_users(self):
        """``(mcp_ro, mcp_rw)``, as sudo records (archived ones included): the only owners of
        MCP keys and connections. Read from the database at every call, never cached."""
        ro = self.env.ref(USER_RO_XMLID, raise_if_not_found=False)
        rw = self.env.ref(USER_RW_XMLID, raise_if_not_found=False)
        empty = self.sudo().browse()
        return (ro.sudo() if ro else empty), (rw.sudo() if rw else empty)
