{
    "name": "bedoo base",
    "summary": "bedoo meta-module: installed apps and server-level guards",
    "version": "20.0.0.1.0",
    "category": "Hidden",
    "license": "LGPL-3",
    "author": "bedoo",
    "depends": [
        "l10n_be",
        "account",
        "purchase",
        "account_edi_ubl_cii",
        "account_peppol",
    ],
    "data": [
        "data/bedoo_peppol_guard.xml",
        "data/bedoo_odoobot.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
    "application": False,
}
