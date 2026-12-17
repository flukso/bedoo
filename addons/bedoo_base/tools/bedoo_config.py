"""Read the server-level ``[bedoo]`` section of the Odoo config file.

These settings belong to the server, not to the database: a database copied to
another server never carries them along. Every missing or unreadable value
falls back to the safe side (role ``dev``, Peppol mode ``test``, no instance id).
"""

import configparser
import logging
import os
import threading

from odoo.tools import config as odoo_config

_logger = logging.getLogger(__name__)

SECTION = 'bedoo'
ROLES = ('dev', 'test', 'prod')
PEPPOL_MODES = ('test', 'demo', 'prod')

_lock = threading.Lock()
_cache = {'path': None, 'mtime': None, 'values': {}}


def _config_path():
    return odoo_config.get('config') or ''


def _read_section():
    path = _config_path()
    try:
        mtime = os.stat(path).st_mtime_ns if path else None
    except OSError:
        mtime = None
    with _lock:
        if _cache['path'] == path and _cache['mtime'] == mtime:
            return _cache['values']
        values = {}
        if mtime is not None:
            parser = configparser.RawConfigParser()
            try:
                parser.read([path], encoding='utf-8')
                if parser.has_section(SECTION):
                    values = {k: v.strip() for k, v in parser.items(SECTION)}
            except (OSError, configparser.Error) as e:
                _logger.warning("bedoo: cannot read [%s] from %s: %s", SECTION, path, e)
                values = {}
        _cache.update(path=path, mtime=mtime, values=values)
        return values


def get(key, default=None):
    value = _read_section().get(key)
    return default if value in (None, '') else value


def role():
    value = (get('role') or 'dev').lower()
    return value if value in ROLES else 'dev'


def peppol_mode():
    """Configured Peppol mode; anything unknown or missing is ``test``."""
    value = (get('peppol_mode') or 'test').lower()
    return value if value in PEPPOL_MODES else 'test'


def prod_allowed():
    """Only the production server may talk to Odoo's Peppol prod endpoint."""
    return role() == 'prod' and peppol_mode() == 'prod'


def nonprod_peppol_mode():
    """The mode to use when prod is not allowed: never ``prod``."""
    mode = peppol_mode()
    return mode if mode in ('test', 'demo') else 'test'


def instance_id():
    return get('instance_id') or ''
