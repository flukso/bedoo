"""Write access through MCP: rw keys of mcp_rw, the allowlist, approval, and how it ends."""

import re
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import McpCase

TOKEN_RE = re.compile(r'"token": "([^"]+)"')


@tagged('post_install', '-at_install', 'bedoo')
class TestWriteAccess(McpCase):
    def enable(self, models=('res.partner',)):
        result = self.env['bedoo.maintenance'].mcp_enable_write(days=3, models=list(models))
        self.give_write_groups(self.rw_user)
        return result['key']

    def approve(self, answer, secret):
        """Confirm a call that waits for approval, as the client does once the person says yes."""
        result = answer['result']
        self.assertFalse(result.get('isError'), answer)
        text = result['content'][0]['text']
        self.assertIn('needs the person', text)
        token = TOKEN_RE.search(text).group(1)
        return self.call_tool('confirm_action', {'token': token}, secret, self.write_server)

    def test_write_with_approval(self):
        secret = self.enable()
        names = self.tool_names(secret, self.write_server)
        self.assertTrue({'create_record', 'update_record', 'confirm_action', 'search_read'} <= names)

        args = {'model': 'res.partner', 'values': {'name': 'bedoo mcp rw partner'}}
        answer = self.call_tool('create_record', args, secret, self.write_server)
        Partner = self.env['res.partner']
        self.assertFalse(Partner.search([('name', '=', 'bedoo mcp rw partner')]), 'written before the approval')
        result = self.tool_ok(self.approve(answer, secret))
        partner = Partner.browse(result['id'])
        self.assertEqual(partner.name, 'bedoo mcp rw partner')
        # attributed to mcp_rw, for the chatter and the audit
        self.assertEqual(partner.create_uid, self.rw_user)

        args = {'model': 'res.partner', 'ids': [partner.id], 'values': {'name': 'bedoo mcp rw renamed'}}
        self.tool_ok(self.approve(self.call_tool('update_record', args, secret, self.write_server), secret))
        self.env.invalidate_all()
        self.assertEqual(partner.name, 'bedoo mcp rw renamed')
        self.assertEqual(partner.write_uid, self.rw_user)

    def test_derived_field_is_refused(self):
        """A field Odoo derives itself cannot be set, on create or on update, and nothing is saved.

        Catches is_company=True on a partner without a VAT number: Odoo derives is_company from
        the VAT, so create_record silently made a person, and update_record set a flag that the
        next recomputation (e.g. a VAT change) takes back.
        """
        secret = self.enable()
        Partner = self.env['res.partner']
        args = {'model': 'res.partner', 'values': {'name': 'bedoo mcp no vat', 'is_company': True}}
        text = self.tool_error(self.approve(self.call_tool('create_record', args, secret, self.write_server), secret))
        self.assertIn('Odoo computes these fields itself', text)
        self.assertIn('is_company', text)
        self.assertFalse(Partner.search([('name', '=', 'bedoo mcp no vat')]), 'saved although refused')

        person = Partner.create({'name': 'bedoo mcp person'})
        args = {'model': 'res.partner', 'ids': [person.id], 'values': {'name': 'bedoo mcp firm', 'is_company': True}}
        text = self.tool_error(self.approve(self.call_tool('update_record', args, secret, self.write_server), secret))
        self.assertIn('is_company', text)
        self.env.invalidate_all()
        self.assertEqual(person.name, 'bedoo mcp person', 'partly saved although refused')
        self.assertFalse(person.is_company)

        # The way that lasts: set what Odoo derives it from.
        args = {'model': 'res.partner', 'ids': [person.id], 'values': {'vat': 'BE0477472701'}}
        self.tool_ok(self.approve(self.call_tool('update_record', args, secret, self.write_server), secret))
        self.env.invalidate_all()
        self.assertTrue(person.is_company)

    def test_allowlist(self):
        secret = self.enable(['res.partner'])
        args = {'model': 'res.partner.category', 'values': {'name': 'bedoo mcp bank'}}
        text = self.tool_error(self.approve(self.call_tool('create_record', args, secret, self.write_server), secret))
        self.assertIn('not open to writing', text)
        args = {'model': 'res.partner', 'values': {'name': 'x', 'image_1920': 'AAAA', 'create_uid': 1}}
        text = self.tool_error(self.approve(self.call_tool('create_record', args, secret, self.write_server), secret))
        self.assertIn('create_uid, image_1920', text)
        self.assertFalse(self.env['res.partner.category'].search([('name', '=', 'bedoo mcp bank')]))

    @mute_logger('odoo.http')
    def test_disable_write_cuts_access_at_once(self):
        secret = self.enable()
        response = self.mcp('initialize', secret, server=self.write_server)
        self.assertEqual(response.status_code, 200)
        # a call waiting for approval when access is cut must not run either
        answer = self.call_tool(
            'create_record', {'model': 'res.partner', 'values': {'name': 'late'}}, secret, self.write_server
        )

        summary = self.env['bedoo.maintenance'].mcp_disable_write()
        self.assertEqual(summary['keys_expired'], 1)

        for method in ('initialize', 'tools/list', 'tools/call'):
            with self.subTest(method=method):
                self.assertEqual(self.mcp(method, secret, server=self.write_server).status_code, 401)
        token = TOKEN_RE.search(answer['result']['content'][0]['text']).group(1)
        response = self.mcp(
            'tools/call', secret, {'name': 'confirm_action', 'arguments': {'token': token}}, self.write_server
        )
        self.assertEqual(response.status_code, 401)
        self.assertFalse(self.env['res.partner'].search([('name', '=', 'late')]))
        # read-only keys keep working
        self.tool_ok(self.call_tool('get_date'))

    @mute_logger('odoo.http')
    def test_expired_and_revoked_rw_keys(self):
        self.enable()
        expired, expired_secret = self.make_key(self.write_server, 'rw', days=1)
        revoked, revoked_secret = self.make_key(self.write_server, 'rw', days=1)
        for secret in (expired_secret, revoked_secret):
            self.assertEqual(self.mcp('initialize', secret, server=self.write_server).status_code, 200)

        expired.expiration_date = fields.Datetime.now() - timedelta(minutes=1)
        revoked.expire_key()
        for secret in (expired_secret, revoked_secret):
            with self.subTest(secret=secret[:9]):
                self.assertEqual(self.mcp('initialize', secret, server=self.write_server).status_code, 401)
        self.assertEqual(expired.state, 'expired')

    @mute_logger('odoo.http')
    def test_archived_mcp_rw(self):
        secret = self.enable()
        self.rw_user.active = False
        self.assertEqual(self.mcp('initialize', secret, server=self.write_server).status_code, 401)
