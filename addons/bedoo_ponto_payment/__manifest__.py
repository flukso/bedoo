{
    'name': 'bedoo Ponto payments',
    'summary': 'Send payment orders to Ponto as SEPA bulk payments, signed at the bank (PSD2 SCA)',
    'version': '20.0.1.0.0',
    'category': 'Accounting',
    'license': 'LGPL-3',
    'author': 'bedoo',
    'depends': [
        'account_banking_sepa_credit_transfer',
        'account_statement_import_online_ponto',
    ],
    'data': [
        'data/ir_cron.xml',
        'views/account_payment_mode_views.xml',
        'views/account_payment_order_views.xml',
    ],
    'installable': True,
    'application': False,
}
