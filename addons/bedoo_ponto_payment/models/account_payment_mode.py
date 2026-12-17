from odoo import fields, models


class AccountPaymentMode(models.Model):
    _inherit = 'account.payment.mode'

    ponto_bulk_payment = fields.Boolean(
        string='Pay through Ponto',
        help='Offer "Pay through Ponto" on confirmed payment orders of this mode: the order is sent '
        'to Ponto as one SEPA bulk payment on the bank account of the order\'s journal, which needs '
        'a Ponto online bank statement provider. A signatory then authorises it at the bank. The '
        'pain.001 file stays available as fallback.',
    )
