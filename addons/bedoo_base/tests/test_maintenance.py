from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import INSTANCE_A, BedooCase

# 1x1 transparent PNG
LOGO_B64 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='

# synthetic, checksum-valid: last two digits = 97 - (first eight mod 97)
VALID_VAT = 'BE0123456749'

COMPANY_VALS = {
    'company': {
        'name': 'bedoo test company (apply_company)',
        'vat': VALID_VAT,
        'company_registry': VALID_VAT[2:],
        'street': 'Examplestraat 1',
        'zip': '1000',
        'city': 'Brussel',
        'country_code': 'BE',
        'email': 'info@example.com',
        'website': 'https://www.example.com',
        'currency': 'EUR',
    },
    'chart_template': 'be_comp',
    'banks': [
        {'journal_name': 'Example Bank', 'iban': 'BE68 5390 0754 7034', 'bic': 'EXAMBEBB'},
    ],
    'layout': {'logo_path': 'ignored.png', 'logo_base64': LOGO_B64},
}


@tagged('post_install', '-at_install', 'bedoo')
class TestMaintenance(BedooCase):
    def test_purge_peppol_identity(self):
        user = self.create_proxy_user()
        key = user.private_key_id
        self.company.sudo().write(
            {
                'account_peppol_proxy_state': 'receiver',
                'account_peppol_migration_key': 'placeholder',
            }
        )
        self.assertTrue(self.ICP.get_str('bedoo.peppol_binding'))

        summary = self.env['bedoo.maintenance'].purge_peppol_identity()

        self.assertEqual(summary['proxy_users_removed'], 1)
        self.assertFalse(user.exists())
        self.assertFalse(key.exists())
        self.assertFalse(self.Users.with_context(active_test=False).search([('proxy_type', '=', 'peppol')]))
        self.assertEqual(self.company.account_peppol_proxy_state, 'not_registered')
        self.assertFalse(self.company.sudo().account_peppol_migration_key)
        self.assertFalse(self.ICP.get_str('bedoo.peppol_binding'))

    def test_after_nonprod_restore(self):
        self.set_conf(role='prod', peppol_mode='prod', instance_id=INSTANCE_A)
        with self.assertRaises(UserError):
            self.env['bedoo.maintenance'].after_nonprod_restore()

        self.set_conf(role='dev', peppol_mode='test', instance_id=INSTANCE_A)
        self.create_proxy_user()
        summary = self.env['bedoo.maintenance'].after_nonprod_restore()
        self.assertEqual(summary['peppol']['proxy_users_removed'], 1)
        self.assertEqual(summary['edi_mode'], 'test')
        self.assertEqual(self.ICP.get_str('account_peppol.edi.mode'), 'test')
        self.assertEqual(summary['database_uuid'], self.ICP.get_str('database.uuid'))

    def test_peppol_status(self):
        self.create_proxy_user()
        status = self.env['bedoo.maintenance'].peppol_status()
        self.assertTrue(status['match'])
        self.assertEqual(status['peppol_mode'], 'test')
        self.assertEqual(status['binding']['instance_id'], INSTANCE_A)
        self.assertEqual(len(status['proxy_users']), 1)

    def test_apply_company_idempotent(self):
        company = self.env['res.company'].create({'name': 'Placeholder company'})
        maintenance = self.env['bedoo.maintenance'].with_company(company)
        BankAccount = self.env['res.partner.bank'].with_context(active_test=False)
        Journal = self.env['account.journal'].with_context(active_test=False)

        first = maintenance.apply_company(COMPANY_VALS)
        journal_count = Journal.search_count([('company_id', '=', company.id), ('type', '=', 'bank')])
        second = maintenance.apply_company(COMPANY_VALS)

        self.assertEqual(first['company_id'], company.id)
        self.assertEqual(first['chart_template']['action'], 'loaded')
        self.assertEqual(second['chart_template']['action'], 'kept')
        self.assertEqual(company.name, COMPANY_VALS['company']['name'])
        self.assertEqual(company.vat, VALID_VAT)
        self.assertEqual(company.country_id.code, 'BE')
        self.assertEqual(company.currency_id.name, 'EUR')
        self.assertEqual(company.chart_template, 'be_comp')
        self.assertEqual(company.partner_id.additional_identifiers.get('BE_EN'), VALID_VAT[2:])

        self.assertEqual(first['banks'][0]['account'], 'created')
        self.assertEqual(first['banks'][0]['journal'], 'created')
        self.assertEqual(second['banks'][0]['account'], 'unchanged')
        self.assertEqual(second['banks'][0]['journal'], 'unchanged')
        accounts = BankAccount.search(
            [
                ('partner_id', '=', company.partner_id.id),
                ('sanitized_account_number', '=', 'BE68539007547034'),
            ]
        )
        self.assertEqual(len(accounts), 1)
        journals = Journal.search([('company_id', '=', company.id), ('bank_account_id', '=', accounts.id)])
        self.assertEqual(len(journals), 1)
        self.assertEqual(journals.name, 'Example Bank')
        self.assertEqual(Journal.search_count([('company_id', '=', company.id), ('type', '=', 'bank')]), journal_count)

    def test_apply_company_invalid_vat(self):
        company = self.env['res.company'].create({'name': 'Placeholder company'})
        vals = {'company': {'name': 'bedoo test company (invalid vat)', 'country_code': 'BE', 'vat': 'BE0123456789'}}
        with self.assertRaisesRegex(UserError, 'invalid VAT'):
            self.env['bedoo.maintenance'].with_company(company).apply_company(vals)


@tagged('post_install', '-at_install', 'bedoo')
class TestOdooBot(BedooCase):
    def test_odoobot_not_installed(self):
        module = self.env['ir.module.module'].search([('name', '=', 'mail_bot')])
        self.assertNotIn(module.state, ('installed', 'to upgrade'), "OdooBot (mail_bot) must stay uninstalled")
