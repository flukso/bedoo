import logging

from requests.exceptions import RequestException

from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

_logger = logging.getLogger(__name__)


class PontoPaymentController(http.Controller):
    @http.route('/bedoo_ponto_payment/return/<int:order_id>', type='http', auth='user', methods=['GET'])
    def ponto_return(self, order_id, **kwargs):
        """Ponto sends the signatory back here after the authorisation at the bank.

        The status is read from Ponto (never taken from the query string), then the user
        lands on the payment order.
        """
        order = request.env['account.payment.order'].browse(order_id).exists()
        try:
            order.check_access('write')
        except AccessError:
            return request.redirect('/odoo')
        if not order:
            return request.redirect('/odoo')
        if kwargs.get('error'):
            order.message_post(body=request.env._('Ponto signing flow returned: %s', kwargs['error']))
        if order.ponto_bulk_payment_id and order.ponto_state in ('unsigned', 'pending'):
            try:
                with request.env.cr.savepoint():
                    order._ponto_refresh_status()
            except (UserError, RequestException) as err:
                _logger.warning('Ponto status of payment order %s not refreshed on return: %s', order.name, err)
                order.message_post(body=request.env._('Ponto status not refreshed: %s', err))
        return request.redirect(f'/odoo/account.payment.order/{order.id}')
