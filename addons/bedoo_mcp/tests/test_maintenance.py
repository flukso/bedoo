"""The bedoo.maintenance methods behind bin/bedoo mcp, and the purge of a restored copy."""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import SQL

from odoo.addons.bedoo_base.tests.common import INSTANCE_A, BedooCase

REDIRECT = 'https://client.example.com/callback'
VERIFIER = 'v' * 43


@tagged('post_install', '-at_install', 'bedoo')
class TestMcpMaintenance(BedooCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Maintenance = cls.env['bedoo.maintenance']
        cls.ro_user, cls.rw_user = cls.env['res.users']._bedoo_mcp_users()
        cls.server = cls.env.ref('bedoo_mcp.mcp_server_read_only')
        cls.write_server = cls.env.ref('bedoo_mcp.mcp_server_write')
        cls.write_tools = cls.env.ref('bedoo_mcp.tool_create_record') | cls.env.ref('bedoo_mcp.tool_update_record')

    def test_defaults(self):
        status = self.Maintenance.mcp_status()
        self.assertTrue(status['mcp_ro_active'])
        self.assertFalse(status['mcp_rw_active'])
        self.assertEqual(status['write_models'], [])
        servers = {server['name']: server for server in status['servers']}
        read_only = servers['bedoo (read-only)']
        self.assertTrue(read_only['active'])
        self.assertFalse(read_only['oauth'])
        self.assertEqual(read_only['scope'], 'bedoo: read only')
        self.assertEqual(set(read_only['tools']), {'get_date', 'list_models', 'get_fields', 'search_read'})
        self.assertEqual(read_only['keys'], [], 'no key is created at install')
        self.assertFalse(servers['bedoo (read/write)']['active'])
        self.assertEqual(servers['bedoo (read/write)']['write_tools'], [])

    def test_enable_write_validation(self):
        for days in (0, 31, True, '7'):
            with self.subTest(days=days), self.assertRaises(UserError):
                self.Maintenance.mcp_enable_write(days=days, models=['account.move'])
        with self.assertRaises(UserError):
            self.Maintenance.mcp_enable_write(models=['no.such.model'])
        with self.assertRaises(UserError):
            self.Maintenance.mcp_enable_write()  # no models named, none set
        self.assertFalse(self.rw_user.active)

    def test_enable_and_disable_write(self):
        ro_key = self.env['mcp.server.key'].create({'name': 'ro', 'server_id': self.server.id})
        result = self.Maintenance.mcp_enable_write(days=5, models=['purchase.order', 'account.move'])
        self.assertTrue(result['key'].startswith('mcpk_'))
        self.assertEqual(result['write_models'], ['account.move', 'purchase.order'])
        self.assertTrue(self.rw_user.active)
        self.assertEqual(self.ICP.get_str('bedoo_mcp.write_models'), 'account.move,purchase.order')
        self.assertTrue(self.write_server.active)
        self.assertEqual(self.write_server.tool_ids & self.write_tools, self.write_tools)
        self.assertEqual(self.write_server.confirm_tool_ids, self.write_tools, 'approval required')
        key = self.env['mcp.server.key'].browse(result['key_id'])
        self.assertEqual((key.user_id, key.bedoo_scope, key.server_id), (self.rw_user, 'rw', self.write_server))
        self.assertAlmostEqual(
            key.expiration_date, fields.Datetime.now() + timedelta(days=5), delta=timedelta(minutes=5)
        )
        self.assertEqual(key._authenticate(self.write_server.key, result['key']), key)
        # the allowlist is kept for the next key
        second = self.Maintenance.mcp_enable_write()
        self.assertEqual(second['write_models'], ['account.move', 'purchase.order'])

        summary = self.Maintenance.mcp_disable_write()
        self.assertEqual(summary['keys_expired'], 2)
        self.assertFalse(self.rw_user.active)
        self.assertFalse(self.write_server.active)
        self.assertFalse(self.write_server.tool_ids & self.write_tools)
        self.assertFalse(self.write_server.confirm_tool_ids)
        self.assertFalse(self.ICP.get_str('bedoo_mcp.write_models'))
        self.assertEqual(key.state, 'expired')
        self.assertFalse(key._authenticate(self.write_server.key, result['key']))
        self.assertEqual(ro_key.state, 'active', 'read-only keys stay')
        status = self.Maintenance.mcp_status()
        self.assertFalse(status['mcp_rw_active'])
        self.assertEqual(status['write_models'], [])

    def test_maintenance_needs_an_administrator(self):
        person = new_test_user(self.env, login='bedoo_mcp_clerk', groups='base.group_user')
        for method in ('mcp_status', 'mcp_disable_write', 'purge_mcp_credentials'):
            with self.subTest(method=method), self.assertRaises(UserError):
                getattr(self.Maintenance.with_user(person), method)()

    def make_credentials(self):
        """One of each: key, OAuth client, code, connection, call waiting for approval."""
        self.server.allow_oauth = True
        key = self.env['mcp.server.key'].create({'name': 'ro', 'server_id': self.server.id})
        key._generate_secret()
        rw = self.Maintenance.mcp_enable_write(models=['res.partner'])
        client = self.env['mcp.oauth.client']._register_client('bedoo test client', [REDIRECT])
        client.sudo().state = 'approved'
        person = new_test_user(
            self.env, login='bedoo_mcp_reader', groups='base.group_user,account.group_account_readonly'
        )
        self.env['mcp.oauth.code']._issue(client, person, self.server, REDIRECT, VERIFIER)
        token = self.env['mcp.oauth.token']._connect(client, person, self.server)
        token._issue_tokens()
        self.env['mcp.server.approval']._ask(key, self.env.ref('ai_tool.current_date'), {})
        return rw

    def count_rows(self):
        counts = {}
        for model in ('mcp.server.key', 'mcp.oauth.client', 'mcp.oauth.code', 'mcp.oauth.token', 'mcp.server.approval'):
            self.env.flush_all()
            self.env.cr.execute(SQL('SELECT count(*) FROM %s', SQL.identifier(self.env[model]._table)))
            counts[model] = self.env.cr.fetchone()[0]
        return counts

    def test_purge(self):
        rw = self.make_credentials()
        self.assertTrue(all(self.count_rows().values()))
        old_url = self.server.key
        summary = self.Maintenance.purge_mcp_credentials()
        self.assertEqual(set(self.count_rows().values()), {0})
        self.assertEqual(summary['mcp.server.key'], 2)
        self.assertNotEqual(self.server.key, old_url)
        self.assertFalse(self.rw_user.active)
        self.assertFalse(self.write_server.active)
        self.assertFalse(self.env['mcp.server.key']._authenticate(self.write_server.key, rw['key']))

    def test_after_nonprod_restore(self):
        self.make_credentials()
        self.set_conf(role='prod', peppol_mode='prod', instance_id=INSTANCE_A)
        with self.assertRaises(UserError):
            self.Maintenance.after_nonprod_restore()
        self.assertTrue(all(self.count_rows().values()), 'nothing purged on the production server')

        self.set_conf(role='dev', peppol_mode='test', instance_id=INSTANCE_A)
        summary = self.Maintenance.after_nonprod_restore()
        self.assertEqual(summary['mcp']['mcp.oauth.token'], 1)
        self.assertIn('peppol', summary)
        self.assertEqual(set(self.count_rows().values()), {0})
