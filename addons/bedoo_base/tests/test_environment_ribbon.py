from unittest.mock import patch

from odoo.tests import tagged

from .common import BedooCase


@tagged('post_install', '-at_install', 'bedoo')
class TestEnvironmentRibbon(BedooCase):
    """The ribbon follows the server's [bedoo] role, never the ribbon.* parameters."""

    def setUp(self):
        super().setUp()
        self.Ribbon = self.env['web.environment.ribbon.backend']
        # parameters a database could carry along: must not change anything
        self.ICP.set_str('ribbon.name', 'FROM PARAMS {db_name}')
        self.ICP.set_str('ribbon.color', '#123456')
        self.ICP.set_str('ribbon.background.color', '#654321')

    def test_dev(self):
        self.set_conf(role='dev')
        ribbon = self.Ribbon.get_environment_ribbon()
        self.assertEqual(ribbon['name'], f'DEV<br/>({self.env.cr.dbname})')
        self.assertEqual(ribbon['color'], '#ffffff')
        self.assertEqual(ribbon['background_color'], 'rgba(25, 135, 84, 0.85)')

    def test_test(self):
        self.set_conf(role='test')
        ribbon = self.Ribbon.get_environment_ribbon()
        self.assertEqual(ribbon['name'], f'TEST<br/>({self.env.cr.dbname})')
        self.assertEqual(ribbon['color'], '#212529')
        self.assertEqual(ribbon['background_color'], 'rgba(253, 126, 20, 0.85)')

    def test_prod_has_no_ribbon(self):
        self.set_conf(role='prod')
        ribbon = self.Ribbon.get_environment_ribbon()
        self.assertFalse(ribbon['name'])
        self.assertFalse(ribbon['color'])
        self.assertFalse(ribbon['background_color'])

    def test_unknown_role_is_dev(self):
        """A missing or unknown role falls back to dev, so the ribbon is shown."""
        self.set_conf(role='bogus')
        self.assertTrue(self.Ribbon.get_environment_ribbon()['name'].startswith('DEV<br/>'))

    def test_db_name_is_escaped(self):
        """The web client sets the name with innerHTML: the database name must not inject markup."""
        self.set_conf(role='test')
        with patch.object(self.env.cr, 'dbname', 'x<img src=x onerror=alert(1)>&'):
            name = self.Ribbon.get_environment_ribbon()['name']
        self.assertEqual(name, 'TEST<br/>(x&lt;img src=x onerror=alert(1)&gt;&amp;)')

    def test_any_user_can_read_it(self):
        self.set_conf(role='dev')
        user = self.env['res.users'].create({'name': 'Ribbon User', 'login': 'ribbon_user@example.com'})
        self.assertTrue(self.Ribbon.with_user(user).get_environment_ribbon()['name'])
