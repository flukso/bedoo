import logging
from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

from .common import RW_DEFAULT_DAYS, RW_MAX_DAYS, SERVER_RW_XMLID, WRITE_MODELS_PARAM, WRITE_TOOL_XMLIDS
from .ir_model import parse_models

_logger = logging.getLogger(__name__)

# The models that hold MCP credentials, with the secrets kept in raw SQL columns.
CREDENTIAL_MODELS = ('mcp.server.approval', 'mcp.oauth.code', 'mcp.oauth.token', 'mcp.oauth.client', 'mcp.server.key')


class BedooMaintenance(models.AbstractModel):
    """``bin/bedoo mcp status|enable-write|disable-write`` and the MCP purge of a clone."""

    _inherit = 'bedoo.maintenance'

    def _mcp_write_tools(self):
        tools = self.env['ai.tool'].sudo().browse()
        for xmlid in WRITE_TOOL_XMLIDS:
            tools |= self.env.ref(xmlid).sudo()
        return tools

    def _mcp_write_server(self):
        return self.env.ref(SERVER_RW_XMLID).sudo()

    @api.model
    def mcp_status(self):
        self._bedoo_check_access()
        ro, rw = self.env['res.users']._bedoo_mcp_users()
        servers = self.env['mcp.server'].sudo().with_context(active_test=False).search([], order='id')
        keys = self.env['mcp.server.key'].sudo().with_context(active_test=False)
        tokens = self.env['mcp.oauth.token'].sudo().with_context(active_test=False)
        write_tools = self._mcp_write_tools()
        return {
            'mcp_ro_active': ro.active,
            'mcp_rw_active': rw.active,
            'write_models': self.env['ir.model']._bedoo_write_models(),
            'servers': [
                {
                    'id': server.id,
                    'name': server.name,
                    'active': server.active,
                    'url_path': f'/mcp/{server.key}',
                    'scope': server.scope_id.name or None,
                    'oauth': server.allow_oauth,
                    'tools': server.tool_ids.mapped('name'),
                    'write_tools': (server.tool_ids & write_tools).mapped('name'),
                    'approval': server.confirm_tool_ids.mapped('name'),
                    'keys': [
                        {
                            'id': key.id,
                            'name': key.name,
                            'user': key.user_id.login,
                            'scope': key.bedoo_scope,
                            'state': key.state,
                            'expires': key.expiration_date,
                        }
                        for key in keys.search([('server_id', '=', server.id)], order='id')
                    ],
                    'connections': [
                        {
                            'id': token.id,
                            'client': token.client_id.name,
                            'client_state': token.client_id.state,
                            'user': token.user_id.login,
                            'person': token.bedoo_person_id.login or None,
                            'scope': token.bedoo_scope,
                            'state': token.state,
                            'refresh_expires': token.refresh_expires,
                        }
                        for token in tokens.search([('server_id', '=', server.id)], order='id')
                    ],
                }
                for server in servers
            ],
        }

    @api.model
    def mcp_enable_write(self, days=RW_DEFAULT_DAYS, models=None, name=None):
        """Open writing: unarchive mcp_rw, set the models the write tools may change, put
        the write tools on the write server (each call needing the person's approval), and
        issue an rw key on it that expires in ``days``.

        Returns the key's secret, which is not stored anywhere: show it once.
        ``models`` defaults to the current allowlist; one of them must name models.
        """
        self._bedoo_check_access()
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= RW_MAX_DAYS:
            raise UserError(self.env._("--days must be a whole number from 1 to %(max)s.", max=RW_MAX_DAYS))
        names = parse_models(','.join(models) if isinstance(models, list | tuple) else models)
        names = names or self.env['ir.model']._bedoo_write_models()
        if not names:
            raise UserError(self.env._("Name the models open to writing, e.g. --models account.move,purchase.order."))
        IrModel = self.env['ir.model']
        unknown = [m for m in names if not IrModel._ai_is_queryable_model(m)]
        if unknown:
            raise UserError(self.env._("Not a model that can be written: %(models)s.", models=', '.join(unknown)))

        _ro, rw = self.env['res.users']._bedoo_mcp_users()
        rw.active = True
        self.env['ir.config_parameter'].sudo().set_str(WRITE_MODELS_PARAM, ','.join(names))
        server = self._mcp_write_server()
        tools = self._mcp_write_tools()
        server.write(
            {
                'active': True,
                'tool_ids': [fields.Command.link(tool.id) for tool in tools],
                'confirm_tool_ids': [fields.Command.link(tool.id) for tool in tools],
            }
        )
        expires = fields.Datetime.now() + timedelta(days=days)
        key = (
            self.env['mcp.server.key']
            .sudo()
            .create(
                {
                    'name': name or f'bedoo mcp enable-write {fields.Date.today()}',
                    'server_id': server.id,
                    'user_id': rw.id,
                    'bedoo_scope': 'rw',
                    'expiration_date': expires,
                }
            )
        )
        secret = key._generate_secret()
        _logger.warning(
            "bedoo: MCP write access enabled until %s for %s (key %s on server %s)", expires, names, key.id, server.id
        )
        return {
            'key': secret,
            'key_id': key.id,
            'server': server.name,
            'url': server.url,
            'expires': expires,
            'write_models': names,
            'approval': server.confirm_tool_ids.mapped('name'),
        }

    @api.model
    def mcp_disable_write(self):
        """Close writing at once: archive mcp_rw, expire every rw key and every key of
        mcp_rw, end its OAuth connections, take the write tools off every server, archive
        the write server and clear the allowlist.

        Each of these alone refuses the next call of an rw key: the key lookup reads the
        user's and the server's active flags and the key's state from the database at
        every request, with no cache in between.
        """
        self._bedoo_check_access()
        _ro, rw = self.env['res.users']._bedoo_mcp_users()
        keys = (
            self.env['mcp.server.key']
            .sudo()
            .search(['&', ('state', '=', 'active'), '|', ('user_id', '=', rw.id), ('bedoo_scope', '=', 'rw')])
        )
        keys.expire_key()
        tokens = (
            self.env['mcp.oauth.token']
            .sudo()
            .search(['&', ('state', '=', 'active'), '|', ('user_id', '=', rw.id), ('bedoo_scope', '=', 'rw')])
        )
        tokens.action_revoke()
        tools = self._mcp_write_tools()
        servers = self.env['mcp.server'].sudo().with_context(active_test=False).search([('tool_ids', 'in', tools.ids)])
        servers.write(
            {
                'confirm_tool_ids': [fields.Command.unlink(tool.id) for tool in tools],
                'tool_ids': [fields.Command.unlink(tool.id) for tool in tools],
            }
        )
        self._mcp_write_server().active = False
        rw.active = False
        self.env['ir.config_parameter'].sudo().set_str(WRITE_MODELS_PARAM, False)
        summary = {
            'mcp_rw_active': rw.active,
            'keys_expired': len(keys),
            'connections_revoked': len(tokens),
            'servers_without_write_tools': len(servers),
        }
        _logger.warning("bedoo: MCP write access disabled: %s", summary)
        return summary

    @api.model
    def purge_mcp_credentials(self):
        """Delete every MCP credential of a restored copy: keys, OAuth clients, codes and
        connections, and the calls waiting for approval. Their secrets live in raw SQL
        columns of those rows, so they go with them. The servers get new URLs, and write
        access is closed."""
        self._bedoo_check_access()
        summary = {}
        for model in CREDENTIAL_MODELS:
            records = self.env[model].sudo().with_context(active_test=False).search([])
            summary[model] = len(records)
            records.unlink()
        servers = self.env['mcp.server'].sudo().with_context(active_test=False).search([])
        for server in servers:
            server.key = str(uuid4())
        summary['server_urls_renewed'] = len(servers)
        summary['write'] = self.mcp_disable_write()
        self.env.flush_all()
        left = {}
        for model in CREDENTIAL_MODELS:
            table = self.env[model]._table
            self.env.cr.execute(SQL('SELECT count(*) FROM %s', SQL.identifier(table)))
            count = self.env.cr.fetchone()[0]
            if count:
                left[model] = count
        if left:
            raise UserError(self.env._("bedoo: MCP credentials left after the purge: %(left)s", left=left))
        _logger.warning("bedoo: MCP credentials purged: %s", summary)
        return summary

    @api.model
    def after_nonprod_restore(self):
        summary = super().after_nonprod_restore()
        summary['mcp'] = self.purge_mcp_credentials()
        return summary
