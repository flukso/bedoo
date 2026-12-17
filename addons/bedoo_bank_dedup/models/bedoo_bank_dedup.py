"""Cross-source matcher between the online feed (Ponto) and file imports (CODA).

Within one source, ``unique_import_id`` already keeps a transaction from being
booked twice. Across sources the ids differ (a Ponto UUID versus a CODA-derived
id), so this matcher compares the transaction itself. The keys it uses are
configured per bank journal (``account.journal.bedoo_dedup_*``); nothing here is
specific to one bank.
"""

import logging
import re
from datetime import date as date_type
from datetime import timedelta

from odoo import Command, api, fields, models

from odoo.addons.base.models.res_partner_bank import sanitize_account_number

_logger = logging.getLogger(__name__)

# the other source a line is compared with
OTHER_SOURCE = {'file': 'online', 'online': 'file'}

# Belgian structured communication: +++123/4567/89012+++ (or *** instead of +++)
_OGM_RE = re.compile(r'[+*]{3}\s*(\d{3})\s*/?\s*(\d{4})\s*/?\s*(\d{5})\s*[+*]{3}')
_STRUCTURED_ONLY_RE = re.compile(r'[\d\s/+*.-]+')
_NOT_ALNUM_RE = re.compile(r'[^0-9A-Z]')
# placeholder SEPA uses when the payer gave no end-to-end id
_EMPTY_REFERENCES = {'NOTPROVIDED', 'NOTAVAILABLE', 'NONREF'}
# a communication shorter than this only matches when equal, never by inclusion
_MIN_INCLUDED_LENGTH = 6


def _is_ogm(digits):
    if len(digits) != 12:
        return False
    check = int(digits[:10]) % 97 or 97
    return check == int(digits[10:])


def normalize_communication(text, structured=False):
    """Return a comparable key for a payment communication, or False.

    A Belgian structured reference becomes its 12 digits, however it is
    written (``+++123/4567/89012+++``, ``***…***``, bare digits). Any other text
    becomes upper case letters and digits only.
    """
    if not text:
        return False
    text = str(text)
    match = _OGM_RE.search(text)
    if match:
        return ''.join(match.groups())
    digits = re.sub(r'\D', '', text)
    if len(digits) == 12 and (structured or (_STRUCTURED_ONLY_RE.fullmatch(text.strip()) and _is_ogm(digits))):
        return digits
    return _NOT_ALNUM_RE.sub('', text.upper()) or False


def normalize_reference(text):
    """Return a comparable key for an end-to-end id or bank reference, or False."""
    if not text:
        return False
    key = _NOT_ALNUM_RE.sub('', str(text).upper())
    if not key or key in _EMPTY_REFERENCES:
        return False
    return key


def _same_account(left, right):
    left, right = sanitize_account_number(left), sanitize_account_number(right)
    if left == right:
        return True
    # a Belgian BBAN (12 digits) on one side and the IBAN on the other
    shorter, longer = sorted((left, right), key=len)
    return len(shorter) >= 10 and longer.endswith(shorter)


def _same_communication(left, right):
    if left == right:
        return True
    shorter, longer = sorted((left, right), key=len)
    return len(shorter) >= _MIN_INCLUDED_LENGTH and shorter in longer


def _to_date(value):
    if not value:
        return False
    if isinstance(value, date_type):
        return fields.Date.to_date(value)
    return fields.Date.to_date(str(value)[:10])


class BedooBankDedup(models.AbstractModel):
    _name = 'bedoo.bank.dedup'
    _description = 'bedoo cross-source bank transaction matcher'

    # key name -> (journal toggle, field holding the key on a line)
    _KEYS = {
        'iban': ('bedoo_dedup_match_iban', 'account_number'),
        'communication': ('bedoo_dedup_match_communication', 'bedoo_dedup_communication'),
        'end_to_end': ('bedoo_dedup_match_end_to_end', 'bedoo_dedup_end_to_end'),
        'bank_ref': ('bedoo_dedup_match_bank_ref', 'bedoo_dedup_bank_ref'),
    }

    @api.model
    def _prepare_keys(self, vals):
        """Fill the comparison keys a parser did not provide.

        Parsers that know their format (CODA, Ponto) set the keys explicitly,
        possibly to False. For any other format the communication falls back to
        the line label.
        """
        if 'bedoo_dedup_communication' not in vals:
            vals['bedoo_dedup_communication'] = normalize_communication(vals.get('payment_ref'))
        if vals.get('bedoo_dedup_value_date'):
            vals['bedoo_dedup_value_date'] = _to_date(vals['bedoo_dedup_value_date'])

    @api.model
    def _verdict(self, journal, vals, candidate):
        """Compare a new line (vals) with an existing line.

        Returns ``(verdict, reason)``. ``reject``: the counterparty account
        differs, so it is another transaction. ``partial``: a key both sides
        carry differs. ``full``: no key differs and at least one agrees.
        ``weak``: only amount and date could be compared.
        """
        agree, conflicts = [], []
        for key, (toggle, field_name) in self._KEYS.items():
            if not journal[toggle]:
                continue
            new, old = vals.get(field_name), candidate[field_name]
            if not (new and old):
                continue
            if key == 'iban':
                same = _same_account(new, old)
            elif key == 'communication':
                same = _same_communication(new, old)
            else:
                same = new == old
            (agree if same else conflicts).append(key)
        if 'iban' in conflicts:
            return 'reject', 'iban'
        if conflicts:
            return 'partial', ', '.join(conflicts)
        if agree:
            return 'full', ', '.join(agree)
        return 'weak', ''

    @api.model
    def _find_candidates(self, journal, vals, source):
        """Lines of the other source that could be this transaction, with their verdict."""
        tolerance = timedelta(days=max(journal.bedoo_dedup_date_tolerance, 0))
        dates = [d for d in (_to_date(vals['date']), vals.get('bedoo_dedup_value_date')) if d]
        low, high = min(dates) - tolerance, max(dates) + tolerance
        currency = journal.currency_id or journal.company_id.currency_id
        amount = float(vals['amount'])
        lines = (
            self.env['account.bank.statement.line']
            .sudo()
            .search(
                [
                    ('journal_id', '=', journal.id),
                    ('bedoo_dedup_source', '=', OTHER_SOURCE[source]),
                    ('state', '!=', 'cancel'),
                    # a line can absorb one transaction of each other source only once
                    ('bedoo_dedup_alias_ids', 'not any', [('source', '=', source)]),
                    ('amount', '>=', amount - 0.01),
                    ('amount', '<=', amount + 0.01),
                    '|',
                    '&',
                    ('date', '>=', low),
                    ('date', '<=', high),
                    '&',
                    ('bedoo_dedup_value_date', '>=', low),
                    ('bedoo_dedup_value_date', '<=', high),
                ],
                order='date, id',
            )
        )
        result = []
        for line in lines:
            if currency.compare_amounts(line.amount, amount):
                continue
            line_dates = [d for d in (line.date, line.bedoo_dedup_value_date) if d]
            if min(abs((a - b).days) for a in dates for b in line_dates) > tolerance.days:
                continue
            verdict, reason = self._verdict(journal, vals, line)
            if verdict != 'reject':
                result.append((line, verdict, reason))
        return result

    @api.model
    def _filter_lines(self, journal, vals_list, source, compare_until):
        """Apply the cross-source filter to the lines about to be created.

        :param journal: bank journal with a primary feed
        :param vals_list: create values of the new lines (``unique_import_id``
            already prefixed); lines kept for creation may be updated in place
            (review state, candidates)
        :param source: ``'file'`` or ``'online'``
        :param compare_until: lines dated after this date are not compared
            (False: none is compared); aliases are always honoured
        :return: ``(kept, skipped, stats)``
        """
        Alias = self.env['bedoo.bank.dedup.alias'].sudo()
        Line = self.env['account.bank.statement.line'].sudo()
        import_ids = [vals['unique_import_id'] for vals in vals_list if vals.get('unique_import_id')]
        existing_ids = set(Line.search([('unique_import_id', 'in', import_ids)]).mapped('unique_import_id'))
        alias_ids = set(Alias.search([('unique_import_id', 'in', import_ids)]).mapped('unique_import_id'))
        kept, skipped = [], []
        stats = {'aliased': 0, 'matched': 0, 'review': 0, 'compared': 0}
        for vals in vals_list:
            self._prepare_keys(vals)
            import_id = vals.get('unique_import_id')
            if import_id in existing_ids:
                # the same source delivered it before: the upstream filter skips it
                kept.append(vals)
                continue
            if import_id and import_id in alias_ids:
                skipped.append(vals)
                stats['aliased'] += 1
                continue
            if not compare_until or _to_date(vals['date']) > compare_until:
                kept.append(vals)
                continue
            stats['compared'] += 1
            candidates = self._find_candidates(journal, vals, source)
            if not candidates:
                kept.append(vals)
                continue
            if len(candidates) == 1 and (
                candidates[0][1] == 'full' or (candidates[0][1] == 'weak' and journal.bedoo_dedup_accept_weak)
            ):
                line = candidates[0][0]
                if import_id:
                    Alias.create({'line_id': line.id, 'unique_import_id': import_id, 'source': source})
                    alias_ids.add(import_id)
                skipped.append(vals)
                stats['matched'] += 1
                _logger.info(
                    'bedoo_bank_dedup: %s line %s is statement line %s of the other source', source, import_id, line.id
                )
                continue
            if len(candidates) > 1:
                reason = self.env._('%(count)s possible matches', count=len(candidates))
            elif candidates[0][1] == 'partial':
                reason = self.env._('amount and date match, but differs on: %(keys)s', keys=candidates[0][2])
            else:
                reason = self.env._('amount and date match, no other key to compare')
            vals.update(
                {
                    'bedoo_dedup_state': 'review',
                    'bedoo_dedup_reason': reason,
                    'bedoo_dedup_candidate_ids': [Command.set([c[0].id for c in candidates])],
                }
            )
            kept.append(vals)
            stats['review'] += 1
        return kept, skipped, stats

    @api.model
    def _stats_message(self, stats, other_source_label):
        parts = []
        if stats['matched']:
            parts.append(
                self.env._(
                    '%(count)s transaction(s) were already booked from %(other)s and were skipped.',
                    count=stats['matched'],
                    other=other_source_label,
                )
            )
        if stats['aliased']:
            parts.append(
                self.env._(
                    '%(count)s transaction(s) were recognised earlier as duplicates and were skipped.',
                    count=stats['aliased'],
                )
            )
        if stats['review']:
            parts.append(
                self.env._(
                    '%(count)s transaction(s) were imported as possible duplicates: review them '
                    '(filter "Possible duplicates").',
                    count=stats['review'],
                )
            )
        return ' '.join(parts)
