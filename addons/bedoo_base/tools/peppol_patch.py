"""Guard on ``account_peppol``'s ``PeppolIAPConnector``.

The connector is a plain Python class, not an Odoo model, so it cannot be
extended through ``_inherit``. Its ``__init__`` is wrapped once per process.
"""

import functools
import logging

from odoo.exceptions import UserError

from odoo.addons.account_peppol.tools import peppol_iap_connector

from . import bedoo_config

_logger = logging.getLogger(__name__)


def _peppol_connector_guard(connector):
    env = connector.env
    if connector.base_url == peppol_iap_connector.PEPPOL_PROXY_URLS['prod'] and not bedoo_config.prod_allowed():
        # Server-wide policy: applies to every database on this server.
        raise UserError(
            env._(
                "bedoo: connecting to Odoo's Peppol production access point is only allowed on the "
                "production server ([bedoo] role = prod and peppol_mode = prod)."
            )
        )
    proxy_users = env['account_edi_proxy_client.user']
    if hasattr(proxy_users, '_bedoo_check_peppol_binding'):  # bedoo_base installed in this database
        proxy_users._bedoo_require_instance_id()
        proxy_users._bedoo_check_peppol_binding()


def _patch_peppol_iap_connector():
    cls = peppol_iap_connector.PeppolIAPConnector
    original_init = cls.__init__
    if getattr(original_init, '_bedoo_patched', False):
        return

    @functools.wraps(original_init)
    def __init__(self, company, *args, **kwargs):
        original_init(self, company, *args, **kwargs)
        _peppol_connector_guard(self)

    __init__._bedoo_patched = True
    cls.__init__ = __init__
    _logger.debug("bedoo: PeppolIAPConnector guard installed")
