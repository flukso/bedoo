import json
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account_peppol.tools.peppol_iap_connector import PeppolIAPConnector
from odoo.addons.bedoo_base.tools import bedoo_config

from .common import INSTANCE_A, INSTANCE_B, BedooCase, NetworkCalled

TEST_URL = 'https://peppol.test.odoo.com/api/peppol/1/participant_status'
PROD_URL = 'https://peppol.api.odoo.com/api/peppol/1/participant_status'


@tagged('post_install', '-at_install', 'bedoo')
class TestPeppolModeGuard(BedooCase):

    def _drop_mode_param(self):
        self.ICP.search([('key', '=', 'account_peppol.edi.mode')]).unlink()

    def test_config_defaults(self):
        self.set_conf()
        self.assertEqual(bedoo_config.role(), 'dev')
        self.assertEqual(bedoo_config.peppol_mode(), 'test')
        self.assertFalse(bedoo_config.prod_allowed())
        self.assertEqual(bedoo_config.instance_id(), '')
        self.set_conf(role='bogus', peppol_mode='bogus')
        self.assertEqual(bedoo_config.role(), 'dev')
        self.assertEqual(bedoo_config.peppol_mode(), 'test')
        self.set_conf(role='dev', peppol_mode='prod')
        self.assertFalse(bedoo_config.prod_allowed())
        self.assertEqual(bedoo_config.nonprod_peppol_mode(), 'test')

    def test_default_resolves_to_test(self):
        self.set_conf()
        self._drop_mode_param()  # upstream would now fall back to 'prod'
        self.assertEqual(self.company._get_peppol_edi_mode(), 'test')

    def test_prod_is_downgraded(self):
        self._drop_mode_param()
        self.set_conf(role='dev', peppol_mode='demo')
        self.assertEqual(self.company._get_peppol_edi_mode(), 'demo')
        self.set_conf(role='dev', peppol_mode='prod')
        self.assertEqual(self.company._get_peppol_edi_mode(), 'test')
        self.set_conf(role='test', peppol_mode='prod')
        self.assertEqual(self.company._get_peppol_edi_mode(), 'test')
        self.set_conf(role='prod', peppol_mode='prod', instance_id=INSTANCE_A)
        self.assertEqual(self.company._get_peppol_edi_mode(), 'prod')

    def test_mode_param(self):
        self.env['bedoo.maintenance']._enforce_peppol_mode()
        self.assertEqual(self.ICP.get_str('account_peppol.edi.mode'), 'test')
        with self.assertRaises(UserError):
            self.ICP.set_str('account_peppol.edi.mode', 'prod')
        self.set_conf(role='prod', peppol_mode='prod', instance_id=INSTANCE_A)
        self.assertFalse(self.env['bedoo.maintenance']._enforce_peppol_mode())
        self.ICP.set_str('account_peppol.edi.mode', 'prod')
        self.assertEqual(self.ICP.get_str('account_peppol.edi.mode'), 'prod')

    def test_prod_proxy_user_refused(self):
        with self.assertRaises(UserError):
            self.create_proxy_user(edi_mode='prod')
        user = self.create_proxy_user(edi_mode='test')
        with self.assertRaises(UserError):
            user.edi_mode = 'prod'

    def test_prod_url_refused(self):
        user = self.create_proxy_user()
        with self.assertRaises(UserError):
            user._make_request(PROD_URL)
        self.requests_post.assert_not_called()

    def test_existing_prod_user_on_nonprod(self):
        self.set_conf(role='prod', peppol_mode='prod', instance_id=INSTANCE_A)
        user = self.create_proxy_user(edi_mode='prod')
        self.set_conf(role='dev', peppol_mode='test', instance_id=INSTANCE_A)
        self.assertEqual(self.company._get_peppol_edi_mode(), 'test')
        with self.assertRaises(UserError):
            user._make_request(TEST_URL)
        with self.assertRaises(UserError):
            PeppolIAPConnector(self.company)
        self.requests_post.assert_not_called()

    def test_connector_prod_refused(self):
        CompanyClass = type(self.env['res.company'])
        with patch.object(CompanyClass, '_get_peppol_edi_mode', return_value='prod'):
            with self.assertRaises(UserError):
                PeppolIAPConnector(self.company)
        connector = PeppolIAPConnector(self.company)
        self.assertEqual(connector.base_url, 'https://peppol.test.odoo.com')

    def test_connector_requires_instance_id(self):
        self.set_conf(role='dev', peppol_mode='test')
        with self.assertRaises(UserError):
            PeppolIAPConnector(self.company)


@tagged('post_install', '-at_install', 'bedoo')
class TestPeppolBinding(BedooCase):

    def test_binding_written_on_create(self):
        self.create_proxy_user()
        binding = json.loads(self.ICP.get_str('bedoo.peppol_binding'))
        self.assertEqual(binding['database_uuid'], self.ICP.get_str('database.uuid'))
        self.assertEqual(binding['instance_id'], INSTANCE_A)
        self.assertEqual(binding['database_name'], self.env.cr.dbname)
        self.assertEqual(binding['edi_mode'], 'test')
        self.assertTrue(binding['bound_at'])

    def test_create_requires_instance_id(self):
        self.set_conf(role='dev', peppol_mode='test')
        with self.assertRaises(UserError):
            self.create_proxy_user()

    def test_matching_binding_lets_request_through(self):
        user = self.create_proxy_user()
        with self.assertRaises(NetworkCalled):
            user._make_request(TEST_URL)
        self.requests_post.assert_called_once()

    def test_changed_instance_id_blocks(self):
        user = self.create_proxy_user()
        self.conf['instance_id'] = INSTANCE_B
        with self.assertRaisesRegex(UserError, INSTANCE_A):
            user._make_request(TEST_URL)
        with self.assertRaises(UserError):
            PeppolIAPConnector(self.company)
        self.requests_post.assert_not_called()
        self.requests_request.assert_not_called()

    def test_changed_database_uuid_blocks(self):
        user = self.create_proxy_user()
        self.ICP.set_str('database.uuid', '11111111-2222-3333-4444-555555555555')
        with self.assertRaises(UserError):
            user._make_request(TEST_URL)
        self.requests_post.assert_not_called()

    def test_changed_database_name_blocks(self):
        """A same-server copy (createdb -T) keeps uuid and instance id, but not the name."""
        user = self.create_proxy_user()
        binding = json.loads(self.ICP.get_str('bedoo.peppol_binding'))
        binding['database_name'] = 'some_other_db'
        self.ICP.set_str('bedoo.peppol_binding', json.dumps(binding))
        with self.assertRaisesRegex(UserError, 'some_other_db'):
            user._make_request(TEST_URL)
        self.requests_post.assert_not_called()

    def test_missing_binding_blocks_on_nonprod(self):
        user = self.create_proxy_user()
        self.ICP.search([('key', '=', 'bedoo.peppol_binding')]).unlink()
        with self.assertRaises(UserError):
            user._make_request(TEST_URL)

    def test_missing_binding_is_created_on_prod(self):
        self.set_conf(role='prod', peppol_mode='prod', instance_id=INSTANCE_A)
        user = self.create_proxy_user(edi_mode='prod')
        self.ICP.search([('key', '=', 'bedoo.peppol_binding')]).unlink()
        # Odoo's assertRaises rolls back to a savepoint, so let the (mocked) request succeed
        self.requests_post.side_effect = None
        self.requests_post.return_value.json.return_value = {'result': {}}
        self.assertEqual(user._make_request(PROD_URL), {})
        self.assertEqual(json.loads(self.ICP.get_str('bedoo.peppol_binding'))['instance_id'], INSTANCE_A)

    def test_crons_noop_on_mismatch(self):
        self.create_proxy_user()
        self.company.sudo().account_peppol_proxy_state = 'receiver'
        UsersClass = type(self.Users)
        with (
            patch.object(UsersClass, '_peppol_get_new_documents') as get_docs,
            patch.object(UsersClass, '_peppol_get_participant_status') as get_status,
        ):
            self.conf['instance_id'] = INSTANCE_B
            with self.assertLogs('odoo.addons.bedoo_base.models.account_edi_proxy_user', level='ERROR') as logs:
                self.Users._cron_peppol_get_new_documents()
                self.Users._cron_peppol_get_participant_status()
            self.assertEqual(len(logs.records), 2)
            get_docs.assert_not_called()
            get_status.assert_not_called()

            self.conf['instance_id'] = INSTANCE_A
            self.Users._cron_peppol_get_new_documents()
            self.Users._cron_peppol_get_participant_status()
            get_docs.assert_called_once()
            get_status.assert_called_once()

    def test_settings_banner(self):
        self.create_proxy_user()
        settings = self.env['res.config.settings'].create({})
        self.assertFalse(settings.bedoo_peppol_guard_message)
        self.conf['instance_id'] = INSTANCE_B
        settings = self.env['res.config.settings'].create({})
        self.assertIn(INSTANCE_A, settings.bedoo_peppol_guard_message)
