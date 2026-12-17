{
    'name': 'bedoo bank deduplication',
    'summary': 'Cross-source duplicate filter between the Ponto feed and CODA imports, with CODA as control statement',
    'version': '20.0.1.0.0',
    'category': 'Accounting',
    'license': 'LGPL-3',
    'author': 'bedoo',
    'depends': [
        'account_statement_import_coda',
        'account_statement_import_online_ponto',
    ],
    'data': [
        'security/ir.access.csv',
        'views/account_journal_views.xml',
        'views/account_bank_statement_line_views.xml',
    ],
    'installable': True,
    'application': False,
}
