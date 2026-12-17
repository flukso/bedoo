from odoo import fields, models

from odoo.addons.ai_tool.models.ai_scope import scope_ids_of

from .common import ATTRIBUTE_KEY, READONLY_KEY, SCOPE_RO_XMLID, SCOPES


class McpServerAccess(models.AbstractModel):
    """The bedoo policy for every MCP credential: keys and OAuth connections.

    A credential is read-only unless it is an ``rw`` credential of ``mcp_rw``. A
    read-only one gets the "bedoo: read only" AI scope on top of its server's (write
    tools are neither listed nor run), and every tool it calls runs in a read-only
    database transaction (``ai.tool._execute_tool``).
    """

    _inherit = 'mcp.server.access'

    bedoo_scope = fields.Selection(
        SCOPES,
        string='Scope',
        required=True,
        default='ro',
        help="Read-only: every tool call runs in a read-only database transaction, so nothing "
        "can be changed. Read/write: only for the MCP read/write user, always with an expiry.",
    )

    def _bedoo_readonly(self):
        """Whether the calls of this credential must not write. Anything short of an rw
        credential of mcp_rw is read-only."""
        self.ensure_one()
        access = self.sudo()
        _ro, rw = self.env['res.users']._bedoo_mcp_users()
        return not (access.bedoo_scope == 'rw' and rw and access.user_id == rw)

    def _bound(self, tools):
        tools = super()._bound(tools)
        if self._bedoo_readonly():
            scope = self.env.ref(SCOPE_RO_XMLID, raise_if_not_found=False)
            if scope:
                ids = scope_ids_of(tools.env.context.get('ai_scope_ids'))
                tools = tools.with_context(ai_scope_ids=sorted({*ids, scope.id}))
        return tools

    def _run_tool(self, payload, tool, arguments, log_vals):
        key = READONLY_KEY if self._bedoo_readonly() else ATTRIBUTE_KEY
        tool = tool.with_context(**{key: True})
        return super()._run_tool(payload, tool, arguments, log_vals)
