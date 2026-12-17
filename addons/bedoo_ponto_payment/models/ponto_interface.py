"""Payment initiation calls on the Ponto API, next to the OCA account information calls.

All HTTP goes through the ``requests`` module object imported by the OCA module
(``account_statement_import_online_ponto.models.ponto_interface``), and the base URL
is read from that module at call time. Login, token renewal and error handling are the
OCA ones, so the credentials stay on the online bank statement provider and there is
one HTTP seam for tests.

Ponto API facts this relies on (custom integration, https://documentation.myponto.com/):
- token: ``POST /oauth2/token`` with HTTP Basic ``client_id:client_secret`` and
  ``grant_type=client_credentials``; no scope parameter, the scope (AIS, or AIS & PIS)
  is fixed when the integration is created in the Ponto dashboard;
- ``POST /accounts/{accountId}/bulk-payments``, ``GET`` / ``DELETE``
  ``/accounts/{accountId}/bulk-payments/{id}``;
- sandbox or live is decided by the credentials, the URL is the same.
"""

import json
import logging

from odoo import models
from odoo.exceptions import UserError

from odoo.addons.account_statement_import_online_ponto.models import ponto_interface as oca_ponto

_logger = logging.getLogger(__name__)

TIMEOUT = 60


class PontoInterface(models.AbstractModel):
    _inherit = 'ponto.interface'

    def _ponto_endpoint(self):
        return oca_ponto.PONTO_ENDPOINT

    def _ponto_json_headers(self, access_data):
        headers = self._get_request_headers(access_data)
        headers['Content-Type'] = 'application/json'
        return headers

    def _ponto_payment_response(self, response):
        """Like ``_get_response_data``, with a hint for missing payment rights."""
        if response.status_code in (401, 403):
            raise UserError(
                self.env._(
                    'Ponto refused the payment request (HTTP %(code)s): %(text)s\n\n'
                    'Check in the Ponto dashboard that the integration has the payment initiation '
                    'scope (AIS & PIS), that payments are activated for the organisation, and that '
                    'the account is part of the integration. Meanwhile you can generate the '
                    'payment file and upload it in your online banking.',
                    code=response.status_code,
                    text=response.text,
                )
            )
        return self._get_response_data(response)

    def _ponto_get_account(self, access_data, account_number):
        """Return the Ponto account resource (dict) of a sanitized IBAN."""
        self._set_access_account(access_data, account_number)
        url = f'{self._ponto_endpoint()}/accounts/{access_data["ponto_account"]}'
        return self._get_request(access_data, url, {}).get('data') or {}

    def _ponto_get_financial_institution(self, access_data, financial_institution_id):
        url = f'{self._ponto_endpoint()}/financial-institutions/{financial_institution_id}'
        return self._get_request(access_data, url, {}).get('data') or {}

    def _ponto_create_bulk_payment(self, access_data, account_id, attributes):
        url = f'{self._ponto_endpoint()}/accounts/{account_id}/bulk-payments'
        payload = {'data': {'type': 'bulkPayment', 'attributes': attributes}}
        _logger.info('Ponto: creating bulk payment %s on account %s', attributes.get('reference'), account_id)
        response = oca_ponto.requests.post(
            url,
            data=json.dumps(payload),
            headers=self._ponto_json_headers(access_data),
            timeout=TIMEOUT,
        )
        return self._ponto_payment_response(response).get('data') or {}

    def _ponto_get_bulk_payment(self, access_data, account_id, bulk_payment_id):
        url = f'{self._ponto_endpoint()}/accounts/{account_id}/bulk-payments/{bulk_payment_id}'
        response = oca_ponto.requests.get(
            url, params={}, headers=self._get_request_headers(access_data), timeout=TIMEOUT
        )
        return self._ponto_payment_response(response).get('data') or {}

    def _ponto_delete_bulk_payment(self, access_data, account_id, bulk_payment_id):
        url = f'{self._ponto_endpoint()}/accounts/{account_id}/bulk-payments/{bulk_payment_id}'
        response = oca_ponto.requests.delete(url, headers=self._get_request_headers(access_data), timeout=TIMEOUT)
        return self._ponto_payment_response(response).get('data') or {}
