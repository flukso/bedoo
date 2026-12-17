from odoo import api, fields, models
from odoo.exceptions import ValidationError


class McpOauthToken(models.Model):
    """An OAuth connection acts as mcp_ro, read-only, for the person who approved it.

    The person still logs in and approves the connection (``/mcp/oauth/authorize``), but
    the connection belongs to mcp_ro: the AI never carries the rights of the person, of
    an administrator in particular. The person is kept in ``bedoo_person_id``; they may
    see and end their connections, and the connection stops working as soon as they are
    archived or no longer allowed to connect (see ``mcp.server._oauth_allows``).
    """

    _inherit = 'mcp.oauth.token'

    bedoo_person_id = fields.Many2one(
        'res.users',
        string='Approved by',
        readonly=True,
        ondelete='cascade',
        index=True,
        help="The person who approved the connection. It acts as the MCP read-only user.",
    )

    @api.constrains('user_id', 'bedoo_scope')
    def _check_bedoo_owner(self):
        ro, _rw = self.env['res.users']._bedoo_mcp_users()
        for token in self.sudo():
            if not ro or token.user_id != ro or token.bedoo_scope != 'ro':
                raise ValidationError(
                    self.env._("An MCP OAuth connection is read-only and belongs to the user 'MCP read-only' (mcp_ro).")
                )

    @api.model
    def _connect(self, client, user, server):
        ro, _rw = self.env['res.users']._bedoo_mcp_users()
        return self.sudo().create(
            {
                'client_id': client.id,
                'user_id': ro.id,
                'server_id': server.id,
                'bedoo_scope': 'ro',
                'bedoo_person_id': user.id,
            }
        )

    @api.model
    def _authenticate(self, server_key, presented):
        token = super()._authenticate(server_key, presented)
        if token and not token._bedoo_person_allowed():
            return self.sudo().browse()
        return token

    def _bedoo_person_allowed(self):
        """Whether the person behind the connection may still connect it, now."""
        self.ensure_one()
        person = self.sudo().bedoo_person_id
        return bool(person) and person.active and not person.share and self.sudo().server_id._oauth_allows(person)

    def action_revoke(self):
        # The person of a connection may end it, though it belongs to mcp_ro.
        mine = self.filtered(lambda token: token.sudo().bedoo_person_id == self.env.user)
        if mine:
            super(McpOauthToken, mine.sudo()).action_revoke()
        if others := self - mine:
            super(McpOauthToken, others).action_revoke()
        return True
