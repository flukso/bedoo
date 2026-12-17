{
    "name": "bedoo invoice XML import",
    "summary": "Bulk import of Peppol BIS 3 (UBL) invoice files with hard deduplication across every UBL source",
    "version": "20.0.1.0.0",
    "category": "Accounting",
    "license": "LGPL-3",
    "author": "bedoo",
    "depends": [
        "account_edi_ubl_cii",
    ],
    "data": [
        "security/ir.access.csv",
        "data/ir_cron.xml",
        "views/xml_import_batch_views.xml",
        "wizard/xml_import_wizard_views.xml",
        "views/account_move_views.xml",
        "views/account_journal_views.xml",
        "views/res_company_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
    "application": False,
}
