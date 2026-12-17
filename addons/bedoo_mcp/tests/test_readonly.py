"""A read-only key cannot write, whatever the tool does and whatever its user may do.

Every write below is attempted with a user that holds write rights (invoicing and partner
manager), through a tool that declares nothing or claims to only read, with ``sudo()``,
raw SQL, writes left in the ORM cache, and the request's own environment. Only the
read-only transaction stands in the way: without it each of these writes goes through
(see the rw control at the end).
"""

from odoo import Command, fields
from odoo.http import request
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import McpCase

PROBE = 'bedoo mcp probe'
CREATED = 'bedoo mcp created'
CHANGED = 'bedoo mcp changed'
MUTE = 'odoo.addons.bedoo_mcp.models.ai_tool'


@tagged('post_install', '-at_install', 'bedoo')
class TestReadOnlyCursor(McpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': PROBE})
        product = cls.env['product.product'].create({'name': 'bedoo mcp product', 'list_price': 100.0})
        cls.invoice = cls.env['account.move'].create(
            {
                'move_type': 'out_invoice',
                'partner_id': cls.partner.id,
                'invoice_date': fields.Date.today(),
                'invoice_line_ids': [Command.create({'product_id': product.id, 'quantity': 2, 'price_unit': 100.0})],
            }
        )
        cls.invoice.action_post()

    def setUp(self):
        super().setUp()
        self.give_write_groups(self.ro_user)

    def probe(self, writer, need=None):
        """Make get_date run ``writer``: a tool with write code, declaring ``need``."""

        def tool(ai_tool):
            writer(ai_tool)
            return {'done': True}

        if need:
            tool._ai_need = need
        self.patch(type(self.env['ai.tool']), '_ai_get_date', tool)

    def assert_nothing_written(self):
        self.env.invalidate_all()
        self.assertEqual(self.partner.name, PROBE)
        self.assertFalse(self.env['res.partner'].search([('name', 'in', (CREATED, CHANGED))]))

    # odoo.sql_db logs every refused statement ("bad query"), as it would on a server
    @mute_logger(MUTE, 'odoo.sql_db')
    def assert_refused(self, writer, need=None):
        self.probe(writer, need)
        before = self.logs(self.key)
        text = self.tool_error(self.call_tool('get_date'))
        self.assertIn('read-only', text)
        log = self.logs(self.key) - before
        self.assertEqual(len(log), 1)
        self.assertIn('read-only', log.error)
        self.assert_nothing_written()

    def test_sudo_create(self):
        def writer(tool):
            tool.env['res.partner'].sudo().create({'name': CREATED})
            tool.env.flush_all()

        self.assert_refused(writer)

    def test_tool_claiming_to_read(self):
        def writer(tool):
            tool.env['res.partner'].sudo().create({'name': CREATED})

        self.assert_refused(writer, need='read')

    def test_write_left_in_cache(self):
        partner_id = self.partner.id

        def writer(tool):
            # Not flushed: the ORM would write it at the end of the request.
            tool.env['res.partner'].browse(partner_id).name = CHANGED

        self.assert_refused(writer)

    def test_raw_sql(self):
        partner_id = self.partner.id

        def writer(tool):
            tool.env.cr.execute('UPDATE res_partner SET name = %s WHERE id = %s', [CHANGED, partner_id])

        self.assert_refused(writer)

    def test_request_environment(self):
        partner_id = self.partner.id

        def writer(tool):
            # The request's cursor, which keeps the call log, not the tool's.
            request.env['res.partner'].sudo().browse(partner_id).name = CHANGED

        self.assert_refused(writer)

    def test_request_environment_flushed(self):
        def writer(tool):
            request.env['res.partner'].sudo().create({'name': CREATED})
            request.env.flush_all()

        self.assert_refused(writer)

    def test_write_tool_hidden_and_refused(self):
        """A write tool on the server of a read-only key is neither listed nor run."""
        self.env['bedoo.maintenance'].mcp_enable_write(models=['res.partner'])
        key, secret = self.make_key(self.write_server)
        names = self.tool_names(secret, self.write_server)
        self.assertIn('search_read', names)
        self.assertNotIn('create_record', names)
        answer = self.call_tool(
            'create_record', {'model': 'res.partner', 'values': {'name': CREATED}}, secret, self.write_server
        )
        self.assertEqual(answer['error']['message'], 'Unknown tool')
        self.assertEqual(self.logs(key).error, 'Tool not allowed by the AI scope')
        self.assert_nothing_written()

    def test_read_tools(self):
        """Reading works, on a read-only cursor of its own, and is logged."""
        seen = {}

        def reader(tool):
            seen['readonly'] = tool.env.cr.readonly
            seen['own_cursor'] = tool.env.cr is not request.env.cr

        self.probe(reader)
        self.tool_ok(self.call_tool('get_date'))
        self.assertEqual(seen, {'readonly': True, 'own_cursor': True})

        result = self.tool_ok(
            self.call_tool(
                'search_read',
                {
                    'model': 'account.move',
                    'domain': [['move_type', '=', 'out_invoice'], ['state', '=', 'posted']],
                    'fields': ['name', 'partner_id', 'amount_total', 'invoice_date'],
                },
            )
        )
        rows = {row['id']: row for row in result['records']}
        self.assertIn(self.invoice.id, rows)
        row = rows[self.invoice.id]
        self.assertEqual(row['name'], self.invoice.name)
        self.assertEqual(row['partner_id'], self.partner.id)
        self.assertEqual(row['amount_total'], self.invoice.amount_total)
        self.assertEqual(row['invoice_date'], self.invoice.invoice_date.isoformat())
        self.assertEqual(len(self.logs(self.key).filtered('response')), 2)

    @mute_logger(MUTE, 'odoo.addons.ai_oca_mcp.models.mcp_server_access')
    def test_log_of_failed_calls(self):
        """Failed read-only calls are logged too: a refused write, a failing tool, an
        unknown tool."""

        def failing(tool):
            raise RuntimeError('boom')

        self.probe(failing)
        self.tool_error(self.call_tool('get_date'))
        self.call_tool('no_such_tool')
        self.tool_error(self.call_tool('search_read', {'model': 'no.such.model'}))
        errors = self.logs(self.key).mapped('error')
        self.assertEqual(len(errors), 3)
        self.assertIn('The tool failed. The administrator can see why in the log.', errors)
        self.assertIn('Tool not found', errors)

    def test_rw_key_writes(self):
        """The control: the same tool through an rw key of mcp_rw writes."""
        self.env['bedoo.maintenance'].mcp_enable_write(models=['res.partner'])
        self.give_write_groups(self.rw_user)
        _key, secret = self.make_key(self.write_server, 'rw', days=1)

        def writer(tool):
            tool.env['res.partner'].sudo().create({'name': CREATED})

        self.probe(writer)
        self.tool_ok(self.call_tool('get_date', secret=secret, server=self.write_server))
        self.assertTrue(self.env['res.partner'].search([('name', '=', CREATED)]))
