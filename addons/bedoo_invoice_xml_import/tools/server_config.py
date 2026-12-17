"""The server-level ``[bedoo]`` section of the Odoo config file, for this module.

Same reading rule as ``bedoo_base.tools.bedoo_config`` (configparser on the file Odoo was
started with), kept here so the module has no hard dependency on bedoo_base. Server settings
never travel with a database copy.
"""

import configparser
import logging
import os

from odoo.tools import config as odoo_config

_logger = logging.getLogger(__name__)

SECTION = 'bedoo'


def get(key):
    path = odoo_config.get('config') or ''
    if not path or not os.path.isfile(path):
        return None
    parser = configparser.RawConfigParser()
    try:
        parser.read([path], encoding='utf-8')
        value = parser.get(SECTION, key, fallback='').strip()
    except (OSError, configparser.Error) as e:
        _logger.warning("bedoo: cannot read [%s] %s from %s: %s", SECTION, key, path, e)
        return None
    return value or None


def xml_import_root():
    """Resolved ``[bedoo] xml_import_root``, or None: folder polling is then disabled."""
    root = get('xml_import_root')
    if not root or not os.path.isabs(root):
        return None
    return os.path.realpath(root)


def resolve_inside_root(path, root):
    """``path`` with symlinks and ``..`` resolved, or None if it is not inside ``root``."""
    if not path or not root or not os.path.isabs(path):
        return None
    real = os.path.realpath(path)
    try:
        inside = os.path.commonpath([root, real]) == root
    except ValueError:
        return None
    return real if inside else None
