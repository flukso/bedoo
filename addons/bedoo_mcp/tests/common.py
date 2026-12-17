import json
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import HttpCase

from odoo.addons.bedoo_base.tests.common import INSTANCE_A
from odoo.addons.bedoo_base.tools import bedoo_config


class McpCase(HttpCase):
    """Calls the real ``/mcp/<server>`` route, as an MCP client does."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.ICP = cls.env['ir.config_parameter'].sudo()
        cls.ro_user, cls.rw_user = cls.env['res.users']._bedoo_mcp_users()
        cls.server = cls.env.ref('bedoo_mcp.mcp_server_read_only')
        cls.write_server = cls.env.ref('bedoo_mcp.mcp_server_write')
        cls.key, cls.secret = cls.make_key(cls.server)

    @classmethod
    def make_key(cls, server, scope='ro', days=None, **vals):
        user = cls.rw_user if scope == 'rw' else cls.ro_user
        vals = {'name': f'test {scope}', 'server_id': server.id, 'user_id': user.id, 'bedoo_scope': scope, **vals}
        if days is not None:
            vals['expiration_date'] = fields.Datetime.now() + timedelta(days=days)
        key = cls.env['mcp.server.key'].sudo().create(vals)
        return key, key._generate_secret()

    def setUp(self):
        super().setUp()
        # never the production server: after_nonprod_restore and friends refuse it
        conf = {'role': 'dev', 'peppol_mode': 'test', 'instance_id': INSTANCE_A}
        self.patch(bedoo_config, 'get', lambda key, default=None: conf.get(key) or default)

    def mcp(self, method, secret=None, params=None, server=None):
        server = server or self.server
        return self.url_open(
            f'/mcp/{server.key}',
            data=json.dumps({'jsonrpc': '2.0', 'id': '1', 'method': method, 'params': params or {}}),
            headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {secret or self.secret}'},
        )

    def call_tool(self, name, arguments=None, secret=None, server=None):
        response = self.mcp('tools/call', secret, {'name': name, 'arguments': arguments or {}}, server)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def tool_ok(self, answer):
        self.assertNotIn('error', answer)
        self.assertFalse(answer['result'].get('isError'), answer)
        return answer['result']['structuredContent']

    def tool_error(self, answer):
        result = answer.get('result') or {}
        self.assertTrue(result.get('isError'), answer)
        return result['content'][0]['text']

    def tool_names(self, secret=None, server=None):
        response = self.mcp('tools/list', secret, server=server)
        self.assertEqual(response.status_code, 200, response.text)
        return {tool['name'] for tool in response.json()['result']['tools']}

    def give_write_groups(self, user):
        """Rights to create and change partners and invoices: what a read-only key must not
        be able to use."""
        user.sudo().group_ids = [
            Command.link(self.env.ref('account.group_account_invoice').id),
            Command.link(self.env.ref('base.group_partner_manager').id),
        ]

    def logs(self, key):
        return self.env['mcp.server.log'].sudo().search([('server_key_id', '=', key.id)], order='id')
