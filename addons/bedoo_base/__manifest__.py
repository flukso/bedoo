{
    "name": "bedoo base",
    "summary": "bedoo meta-module: installed apps and server-level guards",
    "version": "20.0.0.4.2",
    "category": "Hidden",
    "license": "LGPL-3",
    "author": "bedoo",
    "depends": [
        "l10n_be",
        "account",
        "purchase",
        "account_edi_ubl_cii",
        "account_peppol",
        # Phase 2: OCA modules on 20.0 (our forks, see repos.yaml)
        "account_reconcile_oca",
        "account_statement_import_coda",
        "account_statement_import_online_ponto",
        "account_financial_report",
        "account_asset_management",
        "account_banking_sepa_credit_transfer",
        "l10n_be_mis_reports_xml",
        "l10n_be_vat_reports",
        # Phase 3 and 3b: own modules (addons/)
        "bedoo_sepa_be_structured",
        "bedoo_bank_dedup",
        "bedoo_ponto_payment",
        "bedoo_invoice_xml_import",
        # Phase 3c: backend UI (OCA/web, our fork)
        "web_responsive",
        "web_environment_ribbon",
    ],
    "data": [
        "data/bedoo_peppol_guard.xml",
        "data/bedoo_odoobot.xml",
        "data/bedoo_account_groups.xml",
        "data/bedoo_invoice_bank.xml",
        "views/res_config_settings_views.xml",
    ],
    "assets": {
        "web.assets_tests": [
            "bedoo_base/static/tests/tours/**/*",
        ],
    },
    "installable": True,
    "application": False,
}
