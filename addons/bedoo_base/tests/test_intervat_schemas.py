"""Official Intervat XML schemas (tests/data/intervat, see SOURCES.md).

``assert_intervat_valid(testcase, xml, kind)`` validates a generated Intervat file
against the official schema; the Belgian VAT flow tests use it.
"""

import hashlib
import re
from functools import cache

from lxml import etree

from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_path

DATA_DIR = 'bedoo_base/tests/data/intervat'

# kind -> (main schema file, root element)
SCHEMAS = {
    'vat': ('NewTVA-in_v0_9.xsd', '{http://www.minfin.fgov.be/VATConsignment}VATConsignment'),
    'client_listing': (
        'NewLK-in_v0_9.xsd',
        '{http://www.minfin.fgov.be/ClientListingConsignment}ClientListingConsignment',
    ),
    'intra': ('NewICO-in_v0_9.xsd', '{http://www.minfin.fgov.be/IntraConsignment}IntraConsignment'),
}


@cache
def intervat_schema(kind):
    """Compiled official schema for ``kind`` (imports resolve next to the file)."""
    filename = SCHEMAS[kind][0]
    return etree.XMLSchema(etree.parse(file_path(f'{DATA_DIR}/{filename}')))


def assert_intervat_valid(testcase, xml, kind):
    """Fail ``testcase`` unless ``xml`` (bytes/str or element) is a valid Intervat ``kind`` file."""
    if isinstance(xml, str):
        xml = xml.encode()
    tree = etree.fromstring(xml) if isinstance(xml, bytes) else xml
    testcase.assertEqual(tree.tag, SCHEMAS[kind][1], f"{kind}: unexpected root element")
    schema = intervat_schema(kind)
    if not schema.validate(tree):
        errors = '\n'.join(f'line {e.line}: {e.message}' for e in schema.error_log)
        testcase.fail(f"{kind} XML does not validate against {SCHEMAS[kind][0]}:\n{errors}")
    return tree


@tagged('post_install', '-at_install', 'bedoo')
class TestIntervatSchemas(TransactionCase):
    """The schema files are the official ones (hashes in SOURCES.md) and compile."""

    def test_files_match_sources(self):
        """Catches an accidental edit of a vendored schema or a refresh without updating SOURCES.md."""
        with open(file_path(f'{DATA_DIR}/SOURCES.md')) as f:
            recorded = dict(re.findall(r'^\| `([^`]+\.xsd)` \|.*\| `([0-9a-f]{64})` \|$', f.read(), re.M))
        self.assertEqual(len(recorded), 7, "SOURCES.md must list the 7 schema files")
        for name, sha in recorded.items():
            with open(file_path(f'{DATA_DIR}/{name}'), 'rb') as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), sha, name)

    def test_schemas_compile(self):
        """Catches a missing imported schema (the reason the module's own XSDs could not be used)."""
        for kind in SCHEMAS:
            self.assertIsInstance(intervat_schema(kind), etree.XMLSchema, kind)

    def test_rejects_invalid(self):
        """The validator really validates: an empty VAT consignment is refused."""
        empty = b'<VATConsignment xmlns="http://www.minfin.fgov.be/VATConsignment"/>'
        self.assertFalse(intervat_schema('vat').validate(etree.fromstring(empty)))
