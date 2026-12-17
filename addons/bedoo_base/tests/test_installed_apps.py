from odoo.tests import TransactionCase, tagged

# The installed apps are part of bedoo's contract: bedoo_base depends on them.
PHASE2_MODULES = (
    'account_reconcile_oca',
    'account_statement_import_coda',
    'account_statement_import_file',
    'account_statement_import_online_ponto',
    'account_financial_report',
    'account_asset_management',
    'account_banking_sepa_credit_transfer',
    'l10n_be_mis_reports',
    'l10n_be_mis_reports_xml',
    'l10n_be_vat_reports',
    'mis_builder',
)
PHASE3_MODULES = (
    'bedoo_sepa_be_structured',
    'bedoo_bank_dedup',
    'bedoo_ponto_payment',
    'bedoo_invoice_xml_import',
)
PHASE3C_MODULES = (
    'web_responsive',
    'web_environment_ribbon',
)


@tagged('post_install', '-at_install', 'bedoo')
class TestInstalledApps(TransactionCase):
    def test_phase2_modules_installed(self):
        modules = self.env['ir.module.module'].search([('name', 'in', PHASE2_MODULES)])
        states = {m.name: m.state for m in modules}
        for name in PHASE2_MODULES:
            self.assertEqual(states.get(name), 'installed', name)

    def test_phase3_modules_installed(self):
        """bedoo's own Phase 3/3b modules come with bedoo_base (and with `bedoo upgrade`)."""
        modules = self.env['ir.module.module'].search([('name', 'in', PHASE3_MODULES)])
        states = {m.name: m.state for m in modules}
        for name in PHASE3_MODULES:
            self.assertEqual(states.get(name), 'installed', name)

    def test_phase3c_modules_installed(self):
        """The backend UI modules (OCA/web) come with bedoo_base (and with `bedoo upgrade`)."""
        modules = self.env['ir.module.module'].search([('name', 'in', PHASE3C_MODULES)])
        states = {m.name: m.state for m in modules}
        for name in PHASE3C_MODULES:
            self.assertEqual(states.get(name), 'installed', name)

    def test_accounting_admin_has_full_features(self):
        manager = self.env.ref('account.group_account_manager')
        self.assertIn(self.env.ref('account.group_account_user'), manager.all_implied_ids)
        self.assertTrue(self.env.ref('base.user_admin').has_group('account.group_account_user'))


@tagged('post_install', '-at_install', 'bedoo')
class TestPeppolDemoXmlid(TransactionCase):
    def test_mode_param_owns_demo_xmlid(self):
        """account_peppol's demo record must resolve to the parameter bedoo_base manages."""
        self.env['bedoo.maintenance']._enforce_peppol_mode()
        param = self.env.ref('account_peppol.default_account_peppol_edi_mode')
        self.assertEqual(param.key, 'account_peppol.edi.mode')
        self.assertEqual(param.value, 'test')
