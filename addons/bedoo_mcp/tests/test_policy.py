"""Who may own MCP keys and connections, and with which scope."""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

REDIRECT = 'https://client.example.com/callback'


@tagged('post_install', '-at_install', 'bedoo')
class TestKeyPolicy(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ro_user, cls.rw_user = cls.env['res.users']._bedoo_mcp_users()
        cls.server = cls.env.ref('bedoo_mcp.mcp_server_read_only')
        cls.Key = cls.env['mcp.server.key'].sudo()

    def key(self, **vals):
        return self.Key.create({'name': 'test', 'server_id': self.server.id, **vals})

    def in_days(self, days):
        return fields.Datetime.now() + timedelta(days=days)

    def test_mcp_users(self):
        self.assertTrue(self.ro_user.active)
        self.assertFalse(self.rw_user.active, 'mcp_rw is archived until enable-write')
        for user in (self.ro_user, self.rw_user):
            with self.subTest(user=user.login):
                self.assertFalse(user.share)
                self.assertFalse(user.has_group('base.group_system'))
                self.env.cr.execute('SELECT password FROM res_users WHERE id = %s', [user.id])
                self.assertFalse(self.env.cr.fetchone()[0], 'nobody may log in as an MCP user')
        self.assertTrue(self.ro_user.has_group('account.group_account_readonly'))
        self.assertFalse(self.ro_user.has_group('account.group_account_invoice'))
        self.assertTrue(self.rw_user.has_group('account.group_account_invoice'))
        self.assertTrue(self.rw_user.has_group('purchase.group_purchase_user'))
        # purchase orders are readable for mcp_ro (group_account_readonly)
        self.assertTrue(self.env['purchase.order'].with_user(self.ro_user).has_access('read'))
        self.assertFalse(self.env['purchase.order'].with_user(self.ro_user).has_access('write'))

    def test_defaults(self):
        key = self.key()
        self.assertEqual(key.user_id, self.ro_user)
        self.assertEqual(key.bedoo_scope, 'ro')
        # the key wizard of the MCP menus too, whoever uses it
        admin = self.env.ref('base.user_admin')
        wizard = (
            self.env['mcp.server.key.add']
            .with_user(admin)
            .with_context(default_server_id=self.server.id)
            .create({'name': 'from the menu'})
        )
        self.assertEqual(wizard.key_id.user_id, self.ro_user)
        self.assertEqual(wizard.key_id.bedoo_scope, 'ro')

    def test_owners(self):
        admin = self.env.ref('base.user_admin')
        person = new_test_user(self.env, login='bedoo_mcp_person', groups='base.group_user')
        for user in (admin, person, self.rw_user):
            with self.subTest(user=user.login), self.assertRaises(ValidationError):
                self.key(user_id=user.id)
        key = self.key()
        with self.assertRaises(ValidationError):
            key.user_id = admin

    def test_rw_needs_mcp_rw_and_expiry(self):
        with self.assertRaises(ValidationError):
            self.key(user_id=self.ro_user.id, bedoo_scope='rw', expiration_date=self.in_days(7))
        with self.assertRaises(ValidationError):
            self.key(user_id=self.rw_user.id, bedoo_scope='rw', expiration_date=self.in_days(31))
        key = self.key(user_id=self.rw_user.id, bedoo_scope='rw', expiration_date=self.in_days(30))
        with self.assertRaises(ValidationError):
            key.expiration_date = self.in_days(90)
        with self.assertRaises(ValidationError):
            key.user_id = self.ro_user
        # without a date, the upstream default (90 days) is too long for rw
        with self.assertRaises(ValidationError):
            self.key(user_id=self.rw_user.id, bedoo_scope='rw')

    def test_readonly_unless_rw_of_mcp_rw(self):
        ro_key = self.key()
        rw_key = self.key(user_id=self.rw_user.id, bedoo_scope='rw', expiration_date=self.in_days(1))
        self.assertTrue(ro_key._bedoo_readonly())
        self.assertFalse(rw_key._bedoo_readonly())


@tagged('post_install', '-at_install', 'bedoo')
class TestOauthPolicy(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ro_user, cls.rw_user = cls.env['res.users']._bedoo_mcp_users()
        cls.server = cls.env.ref('bedoo_mcp.mcp_server_read_only')
        cls.server.allow_oauth = True
        cls.client = cls.env['mcp.oauth.client']._register_client('bedoo test client', [REDIRECT])
        cls.client.sudo().state = 'approved'
        cls.accountant = new_test_user(
            cls.env, login='bedoo_mcp_accountant', groups='base.group_user,account.group_account_readonly'
        )
        cls.person = new_test_user(cls.env, login='bedoo_mcp_plain', groups='base.group_user')
        cls.Token = cls.env['mcp.oauth.token']

    def connect(self, person):
        token = self.Token._connect(self.client, person, self.server)
        return token, token._issue_tokens()['access_token']

    def test_connection_acts_as_mcp_ro(self):
        token, access = self.connect(self.accountant)
        self.assertEqual(token.user_id, self.ro_user)
        self.assertEqual(token.bedoo_person_id, self.accountant)
        self.assertEqual(token.bedoo_scope, 'ro')
        self.assertTrue(token._bedoo_readonly())
        self.assertEqual(self.Token._authenticate(self.server.key, access), token)
        with self.assertRaises(ValidationError):
            token.sudo().user_id = self.accountant
        with self.assertRaises(ValidationError):
            token.sudo().bedoo_scope = 'rw'

    def test_person_must_read_what_mcp_ro_reads(self):
        self.assertTrue(self.server._oauth_allows(self.accountant))
        self.assertFalse(self.server._oauth_allows(self.person))
        token, access = self.connect(self.accountant)
        self.accountant.group_ids = [fields.Command.unlink(self.env.ref('account.group_account_readonly').id)]
        self.assertFalse(self.Token._authenticate(self.server.key, access))

    def test_archived_person(self):
        token, access = self.connect(self.accountant)
        self.accountant.active = False
        self.assertFalse(self.Token._authenticate(self.server.key, access))

    def test_person_sees_and_ends_own_connection(self):
        token, access = self.connect(self.accountant)
        mine = self.Token.with_user(self.accountant).search([])
        self.assertEqual(mine, token)
        mine.action_revoke()
        self.assertEqual(token.state, 'revoked')
        self.assertFalse(self.Token._authenticate(self.server.key, access))
