"""Smoke tour of the backend UI (Phase 3c): web_responsive layout and the environment ribbon.

The tour (static/tests/tours/bedoo_ui_smoke.js) needs a headless Chromium. Without one,
Odoo's HttpCase raises SkipTest ("Chrome executable not found"), so these tests are
reported as skipped, not failed, on an image without a browser.
"""

from unittest.mock import patch

from odoo import Command
from odoo.tests import HttpCase, tagged

from odoo.addons.bedoo_base.tools import bedoo_config


class BedooUiSmokeCommon(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        customer, vendor = env['res.partner'].create(
            [
                {'name': 'bedoo UI Smoke Customer', 'is_company': True},
                {'name': 'bedoo UI Smoke Vendor', 'is_company': True},
            ]
        )
        product = env['product.product'].create({'name': 'bedoo UI Smoke Service', 'type': 'service'})
        invoice = env['account.move'].create(
            {
                'move_type': 'out_invoice',
                'partner_id': customer.id,
                'invoice_line_ids': [Command.create({'product_id': product.id, 'quantity': 1, 'price_unit': 100.0})],
            }
        )
        invoice.action_post()
        order = env['purchase.order'].create(
            {
                'partner_id': vendor.id,
                'order_line': [Command.create({'product_id': product.id, 'product_qty': 1, 'price_unit': 50.0})],
            }
        )
        order.button_confirm()

    def setUp(self):
        super().setUp()
        # The tour expects the DEV ribbon, whatever role this server has; other keys are read as usual.
        get = bedoo_config.get
        self.startPatcher(
            patch.object(
                bedoo_config, 'get', side_effect=lambda key, default=None: 'dev' if key == 'role' else get(key, default)
            )
        )

    def _run_smoke_tour(self):
        self.start_tour('/odoo', 'bedoo_ui_smoke', login='admin', timeout=180)


@tagged('post_install', '-at_install', 'bedoo', 'bedoo_ui')
class TestUiSmokeDesktop(BedooUiSmokeCommon):
    def test_ui_smoke_desktop(self):
        self._run_smoke_tour()


@tagged('post_install', '-at_install', 'bedoo', 'bedoo_ui')
class TestUiSmokeMobile(BedooUiSmokeCommon):
    # Same viewport and touch mode as Odoo's MobileWebSuite.
    browser_size = '375x667'
    touch_enabled = True

    def test_ui_smoke_mobile(self):
        self._run_smoke_tour()


@tagged('post_install', '-at_install', 'bedoo', 'bedoo_ui')
class TestUiAppIcons(BedooUiSmokeCommon):
    """Clicking app icons in a row opens each app once, without error notifications."""

    def test_ui_app_icons(self):
        self.start_tour('/odoo', 'bedoo_ui_app_icons', login='admin', timeout=180)
