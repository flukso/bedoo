"""Pure helpers on a parsed UBL tree: document type, party identifiers, document key.

No ORM here, so the rules can be read (and tested) in one place. The same functions
serve the bulk import and the hook on Odoo's common UBL decoder path.
"""

import re
import unicodedata

UBL_INVOICE = '{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice'
UBL_CREDIT_NOTE = '{urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2}CreditNote'

DOCUMENT_TYPES = {
    UBL_INVOICE: 'invoice',
    UBL_CREDIT_NOTE: 'credit_note',
}

# Peppol EAS codes whose value is a VAT number (9925 = Belgian VAT, 9906 = Italian VAT, ...).
# The VAT number itself is the canonical form, so 9925:BE0123456749 == VAT BE0123456749.
_VAT_SCHEMES = {
    '9906',
    '9907',
    '9910',
    '9912',
    '9913',
    '9914',
    '9915',
    '9918',
    '9919',
    '9920',
    '9922',
    '9923',
    '9924',
    '9925',
    '9926',
    '9927',
    '9928',
    '9929',
    '9930',
    '9931',
    '9932',
    '9933',
    '9934',
    '9935',
    '9936',
    '9937',
    '9938',
    '9939',
    '9940',
    '9941',
    '9942',
    '9943',
    '9944',
    '9945',
    '9946',
    '9947',
    '9948',
    '9949',
    '9950',
    '9951',
    '9952',
    '9953',
    '9957',
    '9959',
}
# 0208 = Belgian enterprise number (KBO/BCE). It is the VAT number without the "BE" prefix.
_BE_ENTERPRISE_SCHEME = '0208'
_BE_NUMBER = re.compile(r'^[01]\d{9}$')
# Legacy country-qualified schemes (e-FFF / pre-Peppol BIS, still exported by e.g. Billtobox):
# "BE:VAT", "DE:VAT", ... carry a VAT number; "BE:CBE" carries the Belgian enterprise number.
# Other legacy schemes ("FR:SIREN", "NL:KVK", ...) stay qualified like any registry.
_LEGACY_SCHEME = re.compile(r'^([A-Z]{2}):([A-Z]+)$')
_LEGACY_BE_ENTERPRISE_SCHEME = 'BE:CBE'
_CLEAN = re.compile(r'[^A-Z0-9]')


_SWISS_UID = re.compile(r'^CHE\d{9}$')


def swiss_vat_with_suffix(value):
    """A Swiss VAT number given as a bare enterprise UID, with the VAT suffix Odoo requires.

    Swiss VAT numbers are the UID plus ``MWST`` (or TVA/IVA/TPV), and Odoo's Swiss check refuses
    a bare UID such as ``CHE-115.356.067``. Documents that put a bare UID in their VAT field
    (e.g. Billtobox exports) would lose the number when the supplier is created. Anything else
    is returned unchanged.
    """
    clean = _CLEAN.sub('', (value or '').upper())
    if _SWISS_UID.match(clean):
        return f'{clean}MWST'
    return value


def document_type(tree):
    """'invoice', 'credit_note' or None for anything that is not a UBL Invoice/CreditNote."""
    if tree is None:
        return None
    return DOCUMENT_TYPES.get(tree.tag)


def canonical_identifier(value, scheme=None):
    """One canonical string for a party identifier, or None if it is too short to trust.

    VAT-like identifiers keep their country prefix (``BE0123456749``); a Belgian enterprise
    number (scheme 0208, or a bare 10-digit number starting with 0/1) becomes the Belgian VAT
    form, so KBO, VAT and both Belgian Peppol endpoints compare equal. Other schemes are kept
    qualified (``0088:5412345000013``) so different registries never collide.
    """
    clean = _CLEAN.sub('', (value or '').upper())
    if len(clean) < 4:
        return None
    scheme = (scheme or '').strip().upper()
    if scheme == _LEGACY_BE_ENTERPRISE_SCHEME:
        scheme = _BE_ENTERPRISE_SCHEME
    elif (legacy := _LEGACY_SCHEME.match(scheme)) and legacy.group(2) == 'VAT':
        country = legacy.group(1)
        # The VAT number normally carries its country prefix already; add it when it does not.
        if clean[:1].isdigit():
            clean = f'{country}{clean}'
        return clean
    if scheme == _BE_ENTERPRISE_SCHEME or (not scheme and _BE_NUMBER.match(clean)):
        return f'BE{clean}' if _BE_NUMBER.match(clean) else clean
    if scheme in _VAT_SCHEMES:
        if scheme == '9925' and _BE_NUMBER.match(clean):
            return f'BE{clean}'
        return clean
    if scheme:
        return f'{scheme}:{clean}'
    return clean


def _party(tree, role):
    return tree.find(f'./{{*}}{role}/{{*}}Party')


def _vat_nodes(party):
    """PartyTaxScheme/CompanyID nodes, the VAT scheme first."""
    schemes = party.findall('./{*}PartyTaxScheme')
    schemes.sort(key=lambda node: (node.findtext('./{*}TaxScheme/{*}ID') or '').strip().upper() != 'VAT')
    return [node.find('./{*}CompanyID') for node in schemes]


def party_identifiers(tree, role):
    """Ordered list of canonical identifiers of the party in ``role``.

    ``role`` is ``AccountingSupplierParty`` or ``AccountingCustomerParty``. Order of trust: VAT
    number, Peppol endpoint, legal registration, other party identifications.
    """
    party = _party(tree, role)
    if party is None:
        return []
    nodes = [
        *_vat_nodes(party),
        party.find('./{*}EndpointID'),
        party.find('./{*}PartyLegalEntity/{*}CompanyID'),
        *party.findall('./{*}PartyIdentification/{*}ID'),
    ]
    identifiers = []
    for node in nodes:
        if node is None:
            continue
        identifier = canonical_identifier(node.text, node.get('schemeID'))
        if identifier and identifier not in identifiers:
            identifiers.append(identifier)
    return identifiers


def party_label(tree, role):
    """Human-readable party for messages: name and first identifier."""
    party = _party(tree, role)
    if party is None:
        return '?'
    name = (
        party.findtext('./{*}PartyLegalEntity/{*}RegistrationName') or party.findtext('./{*}PartyName/{*}Name') or '?'
    ).strip()
    identifiers = party_identifiers(tree, role)
    return f'{name} ({identifiers[0]})' if identifiers else name


def document_number(tree):
    return ' '.join((tree.findtext('./{*}ID') or '').split())


def issue_date(tree):
    return (tree.findtext('./{*}IssueDate') or '').strip()


def supplier_name_key(tree):
    """Fallback supplier identifier from the name, or None without a name.

    Only for suppliers that carry no VAT number, endpoint or registration at all (e.g. toll
    operators, restaurants abroad, non-EU vendors in Billtobox exports). ``NAME:<name>`` with the
    name upper-cased, accents and punctuation dropped, e.g. ``NAME:VINCIAUTOROUTES``; the prefix
    keeps it from colliding with a real identifier. The country is left out: exports without an
    identifier often carry a default country (Billtobox puts BE), which a later correction would
    change.
    """
    party = _party(tree, 'AccountingSupplierParty')
    if party is None:
        return None
    name = party.findtext('./{*}PartyLegalEntity/{*}RegistrationName') or party.findtext('./{*}PartyName/{*}Name')
    name = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode()
    name = _CLEAN.sub('', name.upper())
    if not name:
        return None
    return f'NAME:{name}'


def document_key(tree, direction):
    """The hard deduplication key of a UBL invoice or credit note.

    ``<direction>|<supplier id>|<cbc:ID>|<cbc:IssueDate>|<document type>``, e.g.
    ``in|BE0123456749|F2025-0042|2025-03-14|invoice``. A supplier without any identifier is keyed
    by name (:func:`supplier_name_key`). ``direction`` is ``out`` when the company
    is the supplier (customer invoice) and ``in`` when it is the customer (vendor bill).

    :raises ValueError: with a readable reason when a key part is missing.
    """
    if direction not in ('in', 'out'):
        raise ValueError(f'unknown direction {direction!r}')
    doc_type = document_type(tree)
    if not doc_type:
        raise ValueError('not a UBL Invoice or CreditNote document')
    supplier = party_identifiers(tree, 'AccountingSupplierParty') or [supplier_name_key(tree)]
    number = document_number(tree)
    date = issue_date(tree)
    missing = [
        label
        for label, value in (
            ('supplier VAT number, endpoint or name', supplier[0]),
            ('document number (cbc:ID)', number),
            ('issue date (cbc:IssueDate)', date),
        )
        if not value
    ]
    if missing:
        raise ValueError('missing ' + ', '.join(missing))
    return '|'.join((direction, supplier[0], number, date, doc_type))
