from unittest.mock import patch

from odoo.tests import TransactionCase

from odoo.addons.bedoo_base.tools import bedoo_config

INSTANCE_A = '00000000-0000-4000-8000-00000000000a'
INSTANCE_B = '00000000-0000-4000-8000-00000000000b'


class NetworkCalled(Exception):
    """Raised by the mocked HTTP layer: the guard let the request through."""


class BedooCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.Users = cls.env['account_edi_proxy_client.user']
        cls.ICP = cls.env['ir.config_parameter'].sudo()

    def setUp(self):
        super().setUp()
        self.conf = {'role': 'dev', 'peppol_mode': 'test', 'instance_id': INSTANCE_A}
        self.startPatcher(
            patch.object(
                bedoo_config,
                'get',
                side_effect=lambda key, default=None: self.conf.get(key) or default,
            )
        )
        # never reach the network, whatever the guard decides
        self.requests_post = self.startPatcher(
            patch(
                'odoo.addons.account_edi_proxy_client.models.account_edi_proxy_user.requests.post',
                side_effect=NetworkCalled,
            )
        )
        self.requests_request = self.startPatcher(
            patch(
                'odoo.addons.account_peppol.tools.peppol_iap_connector.requests.request',
                side_effect=NetworkCalled,
            )
        )

    def set_conf(self, **values):
        self.conf = dict(values)

    def create_proxy_user(self, edi_mode='test', company=None):
        company = company or self.company
        key = self.env['certificate.key'].sudo()._generate_rsa_private_key(company, name='bedoo_test.key')
        return self.Users.sudo().create(
            {
                'id_client': f'bedoo_test_{edi_mode}_{company.id}',
                'company_id': company.id,
                'proxy_type': 'peppol',
                'edi_mode': edi_mode,
                'edi_identification': '0208:0123456789',
                'private_key_id': key.id,
                'refresh_token': 'placeholder-token',
            }
        )
