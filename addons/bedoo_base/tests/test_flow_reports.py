"""Integration tests: financial reports (OCA account_financial_report) and fixed
assets (OCA account_asset_management) on bedoo's stack, with the Belgian
``be_comp`` chart. See the class docstrings."""

import io
import zipfile

from odoo import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class BedooBeCompCase(AccountTestInvoicingCommon):
    """A fresh company on the ``be_comp`` chart, so the tests behave the same on
    a fresh ``bedoo db init`` database and on a demo database."""

    @classmethod
    @AccountTestInvoicingCommon.setup_country('be')
    @AccountTestInvoicingCommon.setup_chart_template('be_comp')
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company

    @classmethod
    def be_account(cls, code):
        account = cls.env['account.account'].search(
            [('code', '=', code), ('company_ids', 'in', cls.company.id)], limit=1
        )
        assert account, f'be_comp account {code} not found'
        return account


@tagged('post_install', '-at_install', 'bedoo')
class TestFlowReports(BedooBeCompCase):
    """Trial balance, aged partner balance and the other OCA accounting reports
    on posted Belgian invoices."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tax21 = cls.env['account.tax'].search(
            [
                ('company_id', '=', cls.company.id),
                ('type_tax_use', '=', 'sale'),
                ('amount_type', '=', 'percent'),
                ('amount', '=', 21.0),
                ('price_include', '=', False),
            ],
            limit=1,
        )
        cls.customer = cls.env['res.partner'].create({'name': 'Report Test Customer'})
        cls.invoices = cls.env['account.move']
        # Due on the invoice date: at 2025-12-31 they are 30, 72 and 138 days late.
        for invoice_date, price in (('2025-08-15', 1000.0), ('2025-10-20', 500.0), ('2025-12-01', 250.0)):
            invoice = cls.env['account.move'].create(
                {
                    'move_type': 'out_invoice',
                    'partner_id': cls.customer.id,
                    'invoice_date': invoice_date,
                    'invoice_date_due': invoice_date,
                    'invoice_payment_term_id': False,
                    'invoice_line_ids': [
                        Command.create(
                            {
                                'name': 'Consulting',
                                'quantity': 1,
                                'price_unit': price,
                                'account_id': cls.be_account('700000').id,
                                'tax_ids': [Command.set(cls.tax21.ids)],
                            }
                        )
                    ],
                }
            )
            invoice.action_post()
            cls.invoices |= invoice

    # helpers

    def _trial_balance_wizard(self):
        return self.env['trial.balance.report.wizard'].create(
            {
                'company_id': self.company.id,
                'date_from': '2025-01-01',
                'date_to': '2025-12-31',
                'target_move': 'posted',
            }
        )

    def _aged_wizard(self, **vals):
        wizard = self.env['aged.partner.balance.report.wizard'].create(
            {
                'company_id': self.company.id,
                'date_at': '2025-12-31',
                'target_move': 'posted',
                'receivable_accounts_only': True,
                **vals,
            }
        )
        # the form does this through an onchange
        wizard.onchange_type_accounts_only()
        return wizard

    def _report_action(self, wizard, method):
        action = getattr(wizard.with_context(discard_logo_check=True), method)()
        # an administrator without a document layout gets the layout configurator
        # first, with the report action in its context
        if action.get('type') != 'ir.actions.report':
            action = action['context']['report_action']
        return action

    def _render_all(self, wizard, html_needles=()):
        """Render a report wizard in HTML, PDF and XLSX, through the actions of
        its buttons, as the web client does. Returns the HTML."""
        Report = self.env['ir.actions.report'].with_context(force_report_rendering=True)
        action = self._report_action(wizard, 'button_export_html')
        html, fmt = Report._render_qweb_html(action['report_name'], wizard.ids, action['data'])
        self.assertEqual(fmt, 'html')
        html = html.decode() if isinstance(html, bytes) else html
        for needle in html_needles:
            self.assertIn(needle, html)

        action = self._report_action(wizard, 'button_export_pdf')
        pdf, fmt = Report._render_qweb_pdf(action['report_name'], wizard.ids, action['data'])
        self.assertEqual(fmt, 'pdf')
        self.assertTrue(pdf.startswith(b'%PDF'), 'not a PDF')

        action = self._report_action(wizard, 'button_export_xlsx')
        self.assertEqual(action['report_type'], 'xlsx')
        xlsx, fmt = Report._render_xlsx(action['report_name'], wizard.ids, action['data'])
        self.assertEqual(fmt, 'xlsx')
        with zipfile.ZipFile(io.BytesIO(xlsx)) as archive:
            self.assertIn('xl/workbook.xml', archive.namelist())
        return html

    # tests

    def test_trial_balance_totals(self):
        """Regression: the trial balance of the 20.0 migration (OCA PR #1584) on
        be_comp accounts. Debit equals credit, and each account shows its amount:
        receivable 400000, output VAT 451000 at 21%, revenue 700000."""
        self.assertTrue(self.tax21, 'no 21% sale tax in be_comp')
        self.assertEqual(sum(self.invoices.mapped('amount_total')), 2117.5)
        wizard = self._trial_balance_wizard()
        values = self.env['report.account_financial_report.trial_balance']._get_report_values(
            wizard.ids, wizard._prepare_report_data()
        )
        rows = [row for row in values['trial_balance'] if row.get('type') == 'account_type']
        by_code = {row['code']: row for row in rows}
        self.assertAlmostEqual(sum(row['debit'] for row in rows), 2117.5)
        self.assertAlmostEqual(sum(row['credit'] for row in rows), 2117.5)
        self.assertAlmostEqual(by_code['400000']['debit'], 2117.5)
        self.assertAlmostEqual(by_code['451000']['credit'], 367.5)
        self.assertAlmostEqual(by_code['700000']['credit'], 1750.0)
        self.assertAlmostEqual(by_code['400000']['ending_balance'], 2117.5)

    def test_aged_partner_balance_buckets(self):
        """Regression: aged partner balance buckets in 20.0. Invoices due
        2025-12-01, 2025-10-20 and 2025-08-15, aged at 2025-12-31, land in
        1-30 days, 61-90 days and older than 120 days."""
        wizard = self._aged_wizard(partner_ids=[Command.set(self.customer.ids)])
        values = self.env['report.account_financial_report.aged_partner_balance']._get_report_values(
            wizard.ids, wizard._prepare_report_data()
        )
        accounts = {account['code']: account for account in values['aged_partner_balance']}
        self.assertEqual(set(accounts), {'400000'})
        receivable = accounts['400000']
        expected = {
            'residual': 2117.5,
            'current': 0.0,
            '30_days': 302.5,
            '60_days': 0.0,
            '90_days': 605.0,
            '120_days': 0.0,
            'older': 1210.0,
        }
        self.assertEqual({key: receivable[key] for key in expected}, expected)
        (partner,) = receivable['partners']
        self.assertEqual(partner['name'], self.customer.name)
        self.assertAlmostEqual(partner['residual'], 2117.5)

    def test_render_trial_balance_and_aged_partner_balance(self):
        """Regression: the HTML, PDF and XLSX exports of the trial balance and
        the aged partner balance raise no error on 20.0 (templates, xlsx writer
        of report_xlsx) and show the amounts."""
        self._render_all(self._trial_balance_wizard(), html_needles=('400000', '2,117.50'))
        self._render_all(
            self._aged_wizard(show_move_line_details=True),
            html_needles=(self.customer.name, '2,117.50'),
        )

    def test_render_other_reports(self):
        """Regression: the general ledger, open items and VAT report render in
        HTML, PDF and XLSX on 20.0."""
        company = {'company_id': self.company.id}
        self._render_all(
            self.env['general.ledger.report.wizard'].create(
                {**company, 'date_from': '2025-01-01', 'date_to': '2025-12-31'}
            ),
            html_needles=('400000',),
        )
        open_items = self.env['open.items.report.wizard'].create(
            {**company, 'date_at': '2025-12-31', 'receivable_accounts_only': True}
        )
        open_items.onchange_type_accounts_only()
        self._render_all(open_items, html_needles=(self.customer.name,))
        self._render_all(
            self.env['vat.report.wizard'].create({**company, 'date_from': '2025-01-01', 'date_to': '2025-12-31'})
        )


@tagged('post_install', '-at_install', 'bedoo')
class TestFlowReportsAccess(BedooBeCompCase):
    """Who can reach the OCA reports and the asset tools on Community."""

    def _user(self, login, groups):
        return new_test_user(
            self.env,
            login=login,
            groups=groups,
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )

    def test_accounting_administrator_reports_and_assets(self):
        """Regression: an accounting administrator (account.group_account_manager
        only) sees the OCA report and asset menus and can open the report and
        asset wizards. Catches the loss of bedoo_base's group implication
        (data/bedoo_account_groups.xml): Community's administrator group does not
        include the full accounting features the OCA menus require."""
        user = self._user('bedoo_reports_admin', 'base.group_user,account.group_account_manager')
        self.assertTrue(user.has_group('account.group_account_user'))
        visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
        for xmlid in (
            'account_financial_report.menu_oca_reports',
            'account_financial_report.menu_trial_balance_wizard',
            'account_financial_report.menu_aged_partner_balance_wizard',
            'account_asset_management.account_asset_menu',
            'account_asset_management.account_asset_compute_menu',
        ):
            self.assertIn(self.env.ref(xmlid).id, visible, f'{xmlid} hidden from an accounting administrator')
        env = self.env(user=user, su=False)
        for model in (
            'trial.balance.report.wizard',
            'aged.partner.balance.report.wizard',
            'account.asset.compute',
            'account.asset.remove',
            'wiz.asset.move.reverse',
            'wiz.account.asset.report',
        ):
            self.assertTrue(env[model].has_access('create'), f'administrator cannot create {model}')
        self.assertTrue(env['account.asset.report'].has_access('read'))
        env['trial.balance.report.wizard'].create(
            {'company_id': self.company.id, 'date_from': '2025-01-01', 'date_to': '2025-12-31'}
        )
        env['account.asset.compute'].create({'date_end': '2025-12-31'})

    def test_readonly_and_billing_users_asset_reports(self):
        """Regression for the access fix on account_asset_management (fork
        commit 1e9fafe6): billing users can run the Financial Assets report, and
        read-only accountants and billing users can read the assets analysis.

        A read-only accountant has the report wizard's access row but cannot
        open it yet: its defaults read asset groups, and the report reads
        assets, which that group has no access to (open gap, not asserted)."""
        readonly = self._user('bedoo_assets_readonly', 'base.group_user,account.group_account_readonly')
        billing = self._user('bedoo_assets_billing', 'base.group_user,account.group_account_invoice')
        for user in (readonly, billing):
            env = self.env(user=user, su=False)
            self.assertTrue(env['account.asset.report'].has_access('read'), f'{user.login}: assets analysis')
            env['account.asset.report'].search([])
            self.assertTrue(env['wiz.account.asset.report'].has_access('create'), f'{user.login}: report wizard')
        self.env(user=billing, su=False)['wiz.account.asset.report'].create(
            {'date_from': '2025-01-01', 'date_to': '2025-12-31'}
        )


@tagged('post_install', '-at_install', 'bedoo')
class TestFlowAssets(BedooBeCompCase):
    """A fixed asset on be_comp accounts: depreciation board, posting, reversal
    and removal."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account_asset = cls.be_account('240000')
        cls.account_depreciation = cls.be_account('240009')
        cls.account_expense = cls.be_account('630200')
        cls.profile = cls.env['account.asset.profile'].create(
            {
                'name': 'Office furniture 5 years',
                'account_asset_id': cls.account_asset.id,
                'account_depreciation_id': cls.account_depreciation.id,
                'account_expense_depreciation_id': cls.account_expense.id,
                'journal_id': cls.company_data['default_journal_misc'].id,
                'method': 'linear',
                'method_time': 'year',
                'method_number': 5,
                'method_period': 'year',
            }
        )

    def _asset(self, **profile_vals):
        if profile_vals:
            self.profile.write(profile_vals)
        asset = self.env['account.asset'].create(
            {
                'name': 'Office desk',
                'profile_id': self.profile.id,
                'purchase_value': 5000.0,
                'date_start': '2025-01-01',
            }
        )
        asset.compute_depreciation_board()
        return asset

    def _depreciations(self, asset):
        return asset.depreciation_line_ids.filtered(lambda line: line.type == 'depreciate').sorted('line_date')

    def test_linear_board_and_first_depreciation(self):
        """Regression: account_asset_management on 20.0 (OCA PR #2408) builds a
        linear board of 5 x 1,000 for 5,000 over 5 years and posts a
        depreciation on the be_comp accounts (630200 / 240009)."""
        asset = self._asset()
        lines = self._depreciations(asset)
        self.assertEqual(
            [(str(line.line_date), line.amount) for line in lines],
            [(f'{year}-12-31', 1000.0) for year in range(2025, 2030)],
        )
        asset.validate()
        self.assertEqual(asset.state, 'open')
        lines[0].create_move()
        move = lines[0].move_id
        self.assertEqual(move.state, 'posted')
        self.assertEqual(str(move.date), '2025-12-31')
        self.assertEqual(
            sorted((line.account_id.code, line.debit, line.credit) for line in move.line_ids),
            [('240009', 0.0, 1000.0), ('630200', 1000.0, 0.0)],
        )
        self.assertEqual(asset.value_depreciated, 1000.0)
        self.assertEqual(asset.value_residual, 4000.0)

    def test_reverse_depreciation_wizard(self):
        """Regression for fork commit 00714f7e: with "allow reversal" on the
        profile, removing a posted depreciation opens the reverse wizard. With
        no specific journal (its default) it used to fail on the required
        journal of account.move.reversal, and it tried to post a reversal that
        Odoo had already posted."""
        asset = self._asset(allow_reversal=True)
        asset.validate()
        line = self._depreciations(asset)[0]
        line.create_move()
        original = line.move_id
        action = line.unlink_move()
        self.assertEqual(action['res_model'], 'wiz.asset.move.reverse')
        wizard = self.env['wiz.asset.move.reverse'].with_context(action['context']).create({})
        self.assertFalse(wizard.journal_id)
        wizard.reverse_move()
        self.assertEqual(original.reversal_move_ids.state, 'posted')
        self.assertEqual(original.reversal_move_ids.journal_id, original.journal_id)
        self.assertFalse(line.move_id)
        self.assertEqual(asset.value_depreciated, 0.0)
        self.assertEqual(asset.value_residual, 5000.0)

    def test_removal_sale_value_in_company_currency(self):
        """Regression for fork commit 410ee9b2: the removal wizard proposes the
        sale value of a sale invoice in another currency converted into the
        company currency (EUR), not as the invoice amount."""
        usd = self.setup_other_currency('USD', rates=[('2025-01-01', 2.0)])
        asset = self._asset()
        asset.validate()
        sale = (
            self.env['account.move']
            .with_context(allow_asset=True)
            .create(
                {
                    'move_type': 'out_invoice',
                    'partner_id': self.partner_a.id,
                    'invoice_date': '2025-06-30',
                    'date': '2025-06-30',
                    'currency_id': usd.id,
                    'invoice_line_ids': [
                        Command.create(
                            {
                                'name': 'Sale of the office desk',
                                'quantity': 1,
                                'price_unit': 1000.0,
                                'tax_ids': [Command.clear()],
                                'asset_id': asset.id,
                            }
                        )
                    ],
                }
            )
        )
        self.assertEqual(sale.invoice_line_ids.asset_id, asset)
        wizard_model = self.env['account.asset.remove'].with_context(active_id=asset.id, active_model='account.asset')
        # USD 1,000 at 2 USD per EUR
        self.assertAlmostEqual(wizard_model._get_sale()['sale_value'], 500.0)
