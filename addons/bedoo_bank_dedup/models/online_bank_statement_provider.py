import logging
from datetime import time, timedelta

from markupsafe import Markup

from odoo import fields, models

from .bedoo_bank_dedup import normalize_communication, normalize_reference

_logger = logging.getLogger(__name__)


class OnlineBankStatementProvider(models.Model):
    _inherit = 'online.bank.statement.provider'

    def _ponto_pull(self, date_since, date_until):
        """A pull that returns has delivered Ponto's transactions up to date_until."""
        lines = super()._ponto_pull(date_since, date_until)
        self._bedoo_dedup_record_coverage(date_until)
        return lines

    def _bedoo_dedup_record_coverage(self, date_until):
        """Advance the journal's covered-until date to the last day of the pulled range.

        The range end is naive UTC. It is capped at now (a pull cannot deliver
        future transactions) and taken in the provider's time zone. A day the
        range only partly covers counts as covered: compare mode for a line
        Ponto did not deliver only costs a lookup, while a day left out would
        let CODA book Ponto's lines of that day a second time.
        """
        self.ensure_one()
        until = self._utc_to_provider_tz(min(date_until, fields.Datetime.now()))
        covered_until = until.date() if until.time() != time.min else until.date() - timedelta(days=1)
        self.journal_id._bedoo_dedup_extend_coverage(covered_until)

    def _ponto_get_transaction_vals(self, transaction):
        vals = super()._ponto_get_transaction_vals(transaction)
        attributes = transaction.get('attributes', {})
        structured = (attributes.get('remittanceInformationType') or '').lower() == 'structured'
        value_date = attributes.get('valueDate')
        vals.update(
            {
                # a value date is a calendar date: take it as given, not shifted by time zone
                'bedoo_dedup_value_date': value_date[:10] if value_date else False,
                'bedoo_dedup_communication': normalize_communication(
                    attributes.get('remittanceInformation'), structured=structured
                ),
                'bedoo_dedup_end_to_end': normalize_reference(attributes.get('endToEndId')),
                'bedoo_dedup_bank_ref': normalize_reference(attributes.get('internalReference')),
            }
        )
        return vals

    def _get_statement_filtered_lines(
        self, unfiltered_lines, statement_values, statement_date_since, statement_date_until
    ):
        lines = super()._get_statement_filtered_lines(
            unfiltered_lines, statement_values, statement_date_since, statement_date_until
        )
        for line_values in lines:
            line_values['bedoo_dedup_source'] = 'online'
        journal = self.journal_id
        if not lines or not journal._bedoo_dedup_active():
            return lines
        # A transaction the feed delivers late (after an outage) may already have
        # been booked from a CODA file: compare every online line with the CODA lines.
        Dedup = self.env['bedoo.bank.dedup']
        kept, _skipped, stats = Dedup._filter_lines(journal, lines, 'online', fields.Date.to_date('9999-12-31'))
        message = Dedup._stats_message(stats, self.env._('a file import (CODA)'))
        if message:
            _logger.info('bedoo_bank_dedup: %s: %s', self.name, message)
            self.message_post(body=Markup('<p>%s</p>') % message)
        return kept
