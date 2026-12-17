"""Payment orders paid through Ponto (SEPA bulk payment), with the pain.001 file as fallback.

State machine (``state`` is account_payment_order's, ``ponto_state`` ours):

    open --Pay through Ponto--> generated + unsigned
    unsigned --signed at the bank--> pending (received, pending, waiting-for-signature, ...)
    unsigned/pending --accepted-*--> uploaded + accepted  (payments posted and reconciled)
    unsigned/pending --rejected / cancelled--> open + rejected/cancelled (retry or pain.001)
    unsigned --Cancel Ponto payment (DELETE)--> open + cancelled

account_payment_order 20.0 has no "done" state: ``uploaded`` is final, and the bank
statement reconciliation confirms the payments, as for an uploaded pain.001 file.

Double payment guards: no pain.001 file while a Ponto bulk payment is unsigned,
pending or accepted; no Ponto bulk payment once a payment file was generated for the
order, or while another one is unsigned, pending or accepted.
"""

import logging
import re

from requests.exceptions import RequestException

from odoo import api, fields, models
from odoo.exceptions import UserError

try:
    from unidecode import unidecode
except ImportError:  # pragma: no cover - account_banking_pain_base requires it
    unidecode = None

_logger = logging.getLogger(__name__)

# Ponto bulk payment status -> our ponto_state. Anything not listed (received, pending,
# waiting-for-signature, partial-acceptance, unknown, or a new value) is "pending" and
# keeps being polled.
FINAL_STATES = {'rejected': 'rejected', 'cancelled': 'cancelled'}
POLLED_STATES = ('unsigned', 'pending')
# a bulk payment in one of these states may still pay (or has paid) the order
BLOCKING_STATES = ('unsigned', 'pending', 'accepted')
MAX_PAYMENTS = 1000  # Ponto: up to 1000 payments in one bulk

# Characters Ponto asks for in names, remittance information and end-to-end ids
# ("to ensure it is not rejected by the financial institution").
PONTO_TEXT_RE = re.compile(r"[^a-zA-Z0-9/\-?:().,'+ ]")
BE_STRUCTURED_RE = re.compile(r'^(?:\+\+\+|\*\*\*)(\d{3})/(\d{4})/(\d{5})(?:\+\+\+|\*\*\*)$')
BE_STRUCTURED_LOOSE_RE = re.compile(r'^(?:\+\+\+|\*\*\*)?(\d{3})/?(\d{4})/?(\d{5})(?:\+\+\+|\*\*\*)?$')


def ponto_status_to_state(status):
    if status == 'unsigned':
        return 'unsigned'
    if status and status.startswith('accepted'):
        return 'accepted'
    return FINAL_STATES.get(status, 'pending')


def ponto_text(value, size):
    """Transliterate to the character set Ponto accepts, collapse blanks, truncate."""
    value = value or ''
    if unidecode:
        value = unidecode(value)
    value = PONTO_TEXT_RE.sub(' ', value)
    return ' '.join(value.split())[:size].strip()


def be_structured_digits(value, strict=True):
    """The 12 digits of a valid Belgian structured communication, else ''.

    ``strict``: only the written form ``+++123/4567/89012+++`` (or ``***``) counts, so a
    free communication that is just 12 digits is not taken for a structured one.
    """
    match = (BE_STRUCTURED_RE if strict else BE_STRUCTURED_LOOSE_RE).match((value or '').replace(' ', ''))
    if not match:
        return ''
    digits = ''.join(match.groups())
    check = int(digits[:10]) % 97 or 97
    return digits if check == int(digits[10:]) else ''


class AccountPaymentOrder(models.Model):
    _inherit = 'account.payment.order'

    ponto_available = fields.Boolean(
        compute='_compute_ponto_available',
        help='The payment mode allows Ponto and the bank journal has a Ponto provider.',
    )
    ponto_state = fields.Selection(
        selection=[
            ('unsigned', 'Awaiting signature'),
            ('pending', 'Processing at the bank'),
            ('accepted', 'Accepted by the bank'),
            ('rejected', 'Rejected'),
            ('cancelled', 'Cancelled'),
        ],
        string='Ponto Status',
        readonly=True,
        copy=False,
        tracking=True,
    )
    ponto_status = fields.Char(string='Ponto Status Code', readonly=True, copy=False)
    ponto_bulk_payment_id = fields.Char(string='Ponto Bulk Payment', readonly=True, copy=False)
    ponto_account_id = fields.Char(string='Ponto Account', readonly=True, copy=False)
    ponto_redirect_url = fields.Char(
        string='Ponto Signing Page',
        readonly=True,
        copy=False,
        help='Ponto authorization portal where a signatory authorises the bulk payment at the bank.',
    )
    ponto_sent_date = fields.Datetime(string='Sent to Ponto', readonly=True, copy=False)
    ponto_last_check = fields.Datetime(string='Ponto Status Checked', readonly=True, copy=False)
    payment_file_generated = fields.Boolean(
        readonly=True,
        copy=False,
        help='A payment file was generated for this order; it can no longer be sent to Ponto.',
    )

    @api.depends('payment_type', 'payment_mode_id.ponto_bulk_payment', 'journal_id')
    def _compute_ponto_available(self):
        for order in self:
            provider = order.journal_id.sudo().online_bank_statement_provider_id
            order.ponto_available = bool(
                order.payment_type == 'outbound'
                and order.payment_mode_id.ponto_bulk_payment
                and provider.service == 'ponto'
            )

    # ------------------------------------------------------------------ guards

    def open2generated(self):
        for order in self:
            if order.ponto_state in BLOCKING_STATES:
                raise UserError(
                    self.env._(
                        'Payment order %(order)s was sent to Ponto (status: %(status)s). Generating a '
                        'payment file as well could pay the suppliers twice. Cancel the Ponto payment '
                        'first, or wait until Ponto reports it rejected.',
                        order=order.name,
                        status=order.ponto_status or order.ponto_state,
                    )
                )
        res = super().open2generated()
        self.write({'payment_file_generated': True})
        return res

    def generated2uploaded(self):
        for order in self:
            if order.ponto_state in POLLED_STATES:
                raise UserError(
                    self.env._(
                        'Payment order %s is waiting for Ponto. It is marked as uploaded '
                        'automatically once the bank accepts the bulk payment; use "Refresh Ponto status".',
                        order.name,
                    )
                )
        return super().generated2uploaded()

    def action_cancel(self):
        for order in self:
            if order.ponto_state in POLLED_STATES:
                raise UserError(
                    self.env._(
                        'Payment order %s has a Ponto bulk payment that is not final yet. Cancel it at '
                        'Ponto first ("Cancel Ponto payment" while it is unsigned), or wait for its status.',
                        order.name,
                    )
                )
        return super().action_cancel()

    def _ponto_check_can_send(self):
        self.ensure_one()
        if not self.ponto_available:
            raise UserError(
                self.env._(
                    'Payment order %s cannot be paid through Ponto: its payment mode does not allow it, '
                    'or its bank journal has no Ponto provider.',
                    self.name,
                )
            )
        if self.ponto_state in BLOCKING_STATES:
            raise UserError(
                self.env._(
                    'Payment order %(order)s already has a Ponto bulk payment (status: %(status)s).',
                    order=self.name,
                    status=self.ponto_status or self.ponto_state,
                )
            )
        if self.payment_file_generated:
            raise UserError(
                self.env._(
                    'A payment file was already generated for payment order %s. Sending it to Ponto as '
                    'well could pay the suppliers twice. If that file was never uploaded to the bank, '
                    'cancel this order and pay the bills with a new one.',
                    self.name,
                )
            )
        if self.state != 'open':
            raise UserError(self.env._('Only a confirmed payment order can be sent to Ponto.'))

    def _ponto_get_provider(self):
        """The Ponto provider of the order's journal, with its credentials (sudo)."""
        self.ensure_one()
        provider = self.journal_id.sudo().online_bank_statement_provider_id
        if provider.service != 'ponto':
            raise UserError(self.env._('Bank journal %s has no Ponto provider.', self.journal_id.display_name))
        if not provider.active or not (provider.username and provider.password):
            # also the state after bedoo's non-prod restore, which purges the credentials
            raise UserError(
                self.env._(
                    'The Ponto provider of bank journal %s is inactive or has no credentials. '
                    'Use "Generate Payment File" instead.',
                    self.journal_id.display_name,
                )
            )
        if not provider.account_number:
            raise UserError(self.env._('Bank journal %s has no bank account number.', self.journal_id.display_name))
        return provider

    # ------------------------------------------------------------- payload

    def _ponto_remittance(self, payment):
        """(remittanceInformationType, remittanceInformation) for one account.payment.

        A payment line with a non-free communication type (structured, ISO, or a BE
        "bba" type added by another module) is sent as structured remittance: the
        12 digits of a Belgian structured communication, otherwise the reference without
        blanks (e.g. an ISO 11649 RF reference). A free communication written as a valid
        ``+++123/4567/89012+++`` is sent as structured too.
        """
        line = payment.payment_line_ids[:1]
        if line.communication_type and line.communication_type != 'normal':
            reference = line.communication or payment.payment_reference or ''
            digits = be_structured_digits(reference, strict=False)
            return 'structured', digits or ponto_text(reference, 35).replace(' ', '')
        text = payment.payment_reference or ''
        digits = be_structured_digits(text)
        if digits:
            return 'structured', digits
        return 'unstructured', ponto_text(text, 140)

    def _ponto_prepare_payment(self, payment):
        bank = payment.partner_bank_id
        if not bank or bank.account_type != 'iban':
            raise UserError(
                self.env._(
                    'Payment %(payment)s to %(partner)s has no IBAN; Ponto only does SEPA payments.',
                    payment=payment.display_name,
                    partner=payment.partner_id.display_name,
                )
            )
        if payment.currency_id.name != 'EUR':
            raise UserError(
                self.env._('Payment %s is not in EUR; Ponto bulk payments are SEPA (EUR) only.', payment.display_name)
            )
        remittance_type, remittance = self._ponto_remittance(payment)
        if not remittance:
            raise UserError(self.env._('Payment %s has no communication.', payment.display_name))
        vals = {
            'currency': 'EUR',
            'amount': payment.currency_id.round(payment.amount),
            'creditorName': ponto_text(bank.holder_name or payment.partner_id.name, 60),
            'creditorAccountReference': bank.sanitized_account_number,
            'creditorAccountReferenceType': 'IBAN',
            'remittanceInformation': remittance,
            'remittanceInformationType': remittance_type,
            # same end-to-end id as the pain.001 file of account_banking_sepa_credit_transfer
            'endToEndId': str(payment.id),
        }
        if bank.bank_bic:
            vals['creditorAgent'] = bank.bank_bic.replace(' ', '').upper()
            vals['creditorAgentType'] = 'BIC'
        return vals

    def _ponto_requested_execution_date(self):
        """One date for the whole bulk payment; False means "as soon as possible"."""
        today = fields.Date.context_today(self)
        dates = {payment.payment_line_date or today for payment in self.payment_ids}
        future = {date for date in dates if date > today}
        if not future:
            return False
        if len(dates) > 1:
            raise UserError(
                self.env._(
                    'The payments of order %s have different execution dates, but a Ponto bulk payment '
                    'has one. Set the payment execution date type to "Immediately" or "Fixed Date" '
                    'and confirm the order again.',
                    self.name,
                )
            )
        return future.pop()

    def _ponto_return_url(self):
        return f'{self.get_base_url()}/bedoo_ponto_payment/return/{self.id}'

    def _ponto_bulk_attributes(self):
        self.ensure_one()
        payments = self.payment_ids.sorted('id')
        if not payments:
            raise UserError(self.env._('Payment order %s has no payments to send.', self.name))
        if len(payments) > MAX_PAYMENTS:
            raise UserError(
                self.env._('A Ponto bulk payment holds at most %s payments; split the order.', MAX_PAYMENTS)
            )
        attributes = {
            'reference': ponto_text(self.name, 35),
            'redirectUri': self._ponto_return_url(),
            'batchBookingPreferred': bool(self.batch_booking),
            'payments': [self._ponto_prepare_payment(payment) for payment in payments],
        }
        execution_date = self._ponto_requested_execution_date()
        if execution_date:
            attributes['requestedExecutionDate'] = fields.Date.to_string(execution_date)
        return attributes

    # ------------------------------------------------------------- actions

    def action_ponto_send(self):
        """Send the confirmed order to Ponto as one bulk payment and open the signing page."""
        self.ensure_one()
        self._ponto_check_can_send()
        provider = self._ponto_get_provider()
        attributes = self._ponto_bulk_attributes()
        interface = self.env['ponto.interface']
        try:
            access_data = interface._login(provider.username, provider.password)
            account = interface._ponto_get_account(access_data, provider.account_number)
            account_attrs = account.get('attributes') or {}
            if account_attrs.get('currency') not in (None, 'EUR'):
                raise UserError(self.env._('The Ponto account of this journal is not a EUR account.'))
            institution_id = (
                ((account.get('relationships') or {}).get('financialInstitution') or {}).get('data') or {}
            ).get('id')
            if institution_id:
                institution = interface._ponto_get_financial_institution(access_data, institution_id)
                self._ponto_check_institution(institution.get('attributes') or {}, attributes)
            data = interface._ponto_create_bulk_payment(access_data, account['id'], attributes)
        except RequestException as err:
            raise UserError(
                self.env._(
                    'Ponto could not be reached (%s). Use "Generate Payment File" and upload the file '
                    'in your online banking instead.',
                    err,
                )
            ) from err
        bulk_id = data.get('id')
        if not bulk_id:
            raise UserError(self.env._('Ponto returned no bulk payment id: %s', data))
        status = (data.get('attributes') or {}).get('status') or 'unsigned'
        redirect = (data.get('links') or {}).get('redirect') or False
        previous = self.ponto_bulk_payment_id
        self.write(
            {
                'ponto_bulk_payment_id': bulk_id,
                'ponto_account_id': account['id'],
                'ponto_redirect_url': redirect,
                'ponto_status': status,
                'ponto_state': ponto_status_to_state(status),
                'ponto_sent_date': fields.Datetime.now(),
                'ponto_last_check': fields.Datetime.now(),
                'state': 'generated',
                'date_generated': fields.Date.context_today(self),
                'generated_user_id': self.env.uid,
            }
        )
        body = self.env._(
            'Sent to Ponto as bulk payment %(bulk)s (%(count)s payments).',
            bulk=bulk_id,
            count=len(attributes['payments']),
        )
        if previous:
            body += ' ' + self.env._('It replaces the earlier bulk payment %s.', previous)
        if not redirect:
            body += ' ' + self.env._('Ponto returned no signing link: sign the bulk payment in the Ponto dashboard.')
        self.message_post(body=body)
        return self.action_ponto_open_redirect() if redirect else True

    def _ponto_check_institution(self, institution, attributes):
        """Refuse what the bank does not support, before creating anything at Ponto."""
        name = institution.get('name') or self.journal_id.display_name
        if institution.get('bulkPaymentsEnabled') is False:
            raise UserError(
                self.env._(
                    '%s does not support bulk payments through Ponto. Use "Generate Payment File" and '
                    'upload the file in your online banking.',
                    name,
                )
            )
        if attributes.get('requestedExecutionDate') and institution.get('futureDatedPaymentsAllowed') is False:
            raise UserError(
                self.env._(
                    '%s does not accept future-dated payments through Ponto. Set the payment execution '
                    'date type to "Immediately", or use the payment file.',
                    name,
                )
            )

    def action_ponto_open_redirect(self):
        self.ensure_one()
        if self.ponto_state != 'unsigned' or not self.ponto_redirect_url:
            raise UserError(self.env._('There is no Ponto bulk payment to sign for order %s.', self.name))
        # refuse on a restored copy whose Ponto provider was purged: the link signs a real payment
        self._ponto_get_provider()
        return {'type': 'ir.actions.act_url', 'url': self.ponto_redirect_url, 'target': 'self'}

    def action_ponto_refresh(self):
        for order in self:
            if order.ponto_bulk_payment_id and order.ponto_state in POLLED_STATES:
                order._ponto_refresh_status()
        return True

    def action_ponto_cancel(self):
        """Delete an unsigned bulk payment at Ponto, so the order can be paid another way."""
        self.ensure_one()
        if self.ponto_state != 'unsigned':
            raise UserError(self.env._('Only an unsigned Ponto bulk payment can be cancelled from Odoo.'))
        provider = self._ponto_get_provider()
        interface = self.env['ponto.interface']
        try:
            access_data = interface._login(provider.username, provider.password)
            # it may have been signed in the meantime: look first
            self._ponto_refresh_status(access_data)
            if self.ponto_state != 'unsigned':
                return True
            interface._ponto_delete_bulk_payment(access_data, self.ponto_account_id, self.ponto_bulk_payment_id)
        except RequestException as err:
            raise UserError(self.env._('Ponto could not be reached (%s).', err)) from err
        self._ponto_apply_status('cancelled', note=self.env._('Deleted at Ponto from Odoo.'))
        return True

    # ------------------------------------------------------------- status

    def _ponto_refresh_status(self, access_data=None):
        self.ensure_one()
        interface = self.env['ponto.interface']
        try:
            if access_data is None:
                provider = self._ponto_get_provider()
                access_data = interface._login(provider.username, provider.password)
            data = interface._ponto_get_bulk_payment(access_data, self.ponto_account_id, self.ponto_bulk_payment_id)
        except RequestException as err:
            raise UserError(self.env._('Ponto could not be reached (%s).', err)) from err
        status = (data.get('attributes') or {}).get('status')
        if not status:
            raise UserError(self.env._('Ponto returned no status for bulk payment %s.', self.ponto_bulk_payment_id))
        self._ponto_apply_status(status)

    def _ponto_apply_status(self, status, note=None):
        """Store a Ponto status and move the order accordingly."""
        self.ensure_one()
        old_state = self.ponto_state
        new_state = ponto_status_to_state(status)
        self.write({'ponto_status': status, 'ponto_state': new_state, 'ponto_last_check': fields.Datetime.now()})
        if new_state == old_state:
            return
        body = self.env._('Ponto bulk payment %(bulk)s: %(status)s.', bulk=self.ponto_bulk_payment_id, status=status)
        if note:
            body += ' ' + note
        if new_state == 'accepted' and self.state == 'generated':
            self.generated2uploaded()
            body += ' ' + self.env._('The bank accepted it: the payments are posted.')
        elif new_state in ('rejected', 'cancelled') and self.state == 'generated':
            self.write({'state': 'open'})
            body += ' ' + self.env._(
                'The order is back to confirmed: send it to Ponto again, or generate the payment file '
                'and upload it in your online banking.'
            )
        self.message_post(body=body)

    @api.model
    def _cron_ponto_refresh_status(self):
        orders = self.sudo().search([('ponto_state', 'in', POLLED_STATES), ('ponto_bulk_payment_id', '!=', False)])
        for order in orders:
            try:
                with self.env.cr.savepoint():
                    order._ponto_refresh_status()
            except UserError as err:
                _logger.warning('Ponto status of payment order %s not refreshed: %s', order.name, err)
