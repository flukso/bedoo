"""Belgian structured communication (OGM/VCS, "BBA").

12 digits; the last 2 are the first 10 modulo 97, with 97 instead of 0. Written as
``+++123/4567/89012+++``, ``***123/4567/89012***`` or bare ``123456789012``.

Odoo's ``account.tools.is_valid_structured_reference_be`` is not reused: it accepts
check digits ``00`` (which no Belgian bank issues, the rule says 97) and its sanitizer
only strips the delimiters when the slashes are there too.
"""

import re

_BE_STRUCTURED_RE = re.compile(r"(\+{3}|\*{3})?(\d{3})/?(\d{4})/?(\d{5})(\+{3}|\*{3})?")


def normalize_be_structured_reference(reference):
    """Return the 12 digits of a valid Belgian structured communication, else False.

    Whitespace is ignored. The delimiters, if any, must be the same on both sides.
    """
    if not reference or not isinstance(reference, str):
        return False
    match = _BE_STRUCTURED_RE.fullmatch(re.sub(r"\s", "", reference))
    if not match or match.group(1) != match.group(5):
        return False
    digits = "".join(match.group(2, 3, 4))
    if int(digits[10:]) != (int(digits[:10]) % 97 or 97):
        return False
    return digits
