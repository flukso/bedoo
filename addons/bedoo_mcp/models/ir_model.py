import re

from odoo import models
from odoo.exceptions import UserError

from odoo.addons.ai_tool.tools import aitool

from .common import WRITE_MODELS_PARAM


def parse_models(text):
    """The model names of a comma or space separated list."""
    return sorted({name for name in re.split(r'[\s,]+', text or '') if name})


class IrModel(models.Model):
    """Minimal write tools, for the models of the allowlist only.

    They run with the rights of the credential's user (mcp_rw for an rw key), may only
    set fields the read tools may show (ai_tool_read: not forbidden to AI, not binary,
    readable by the user), and are listed by bin/bedoo mcp enable-write as needing the
    person's approval. A read-only credential runs them in a read-only transaction, so
    they fail there whatever the allowlist says.
    """

    _inherit = 'ir.model'

    def _bedoo_write_models(self):
        return parse_models(self.env['ir.config_parameter'].sudo().get_str(WRITE_MODELS_PARAM))

    def _bedoo_write_target(self, model):
        if not isinstance(model, str) or model not in self._bedoo_write_models():
            raise UserError(self.env._("Model '%(model)s' is not open to writing through MCP.", model=model))
        return self._ai_target(model)

    def _bedoo_write_values(self, model, values):
        if not isinstance(values, dict) or not values:
            raise UserError(self.env._("'values' must map field names to values."))
        target = self.env[model]
        readable = self._ai_readable_field_names(model)
        refused = sorted(
            name
            for name in values
            if name not in readable
            or name in models.MAGIC_COLUMNS
            or not (target._fields[name].store or target._fields[name].inverse)
        )
        if refused:
            raise UserError(self.env._("These fields cannot be set: %(fields)s.", fields=', '.join(refused)))
        # Fields Odoo derives itself and does not let users edit (computed, read-only, no inverse),
        # e.g. res.partner.is_company from the VAT number: a value written there only lasts until
        # the next recomputation, on create at once, on update whenever a dependency changes.
        derived = sorted(
            name
            for name in values
            if target._fields[name].compute and target._fields[name].readonly and not target._fields[name].inverse
        )
        if derived:
            raise UserError(
                self.env._(
                    "Odoo computes these fields itself; set the fields they are derived from instead: %(fields)s.",
                    fields=', '.join(derived),
                )
            )
        return values

    def _bedoo_check_kept(self, records, values):
        """Refuse the call when Odoo did not keep a value it was given.

        Read-only computed fields are refused up front (_bedoo_write_values); this catches the
        editable ones (``readonly=False``) that Odoo still recomputes away as their dependencies
        settle, so the call would report success with another value in the database. Raised
        inside the caller's savepoint, so nothing of the call is kept. Relational lists are not
        compared.
        """
        changed = []
        for name, given in values.items():
            field = records._fields[name]
            if not field.compute or field.type in ('one2many', 'many2many'):
                continue
            expected = field.convert_to_cache(given, records[:1])
            for record in records:
                kept = field.convert_to_cache(record[name], record)
                if kept != expected:
                    changed.append(f'{name} (given {given!r}, Odoo set {record[name]!r} on record {record.id})')
                    break
        if changed:
            raise UserError(
                self.env._(
                    "Odoo computes these fields itself and did not keep the given value, so nothing was "
                    "saved: %(fields)s.",
                    fields='; '.join(changed),
                )
            )

    @aitool(
        input_schema={
            'model': {'type': 'string'},
            'values': {'type': 'object', 'additionalProperties': True},
        },
        required_inputs=['model', 'values'],
        output_schema={'id': {'type': 'integer'}},
        need='write',
    )
    def _bedoo_mcp_create_record(self, model, values):
        target = self._bedoo_write_target(model)
        values = self._bedoo_write_values(model, values)
        with self.env.cr.savepoint():
            record = target.create(values)
            self._bedoo_check_kept(record, values)
            # Flush as the tool's user (mcp_rw) before the savepoint closes: closing it flushes
            # through the request's default environment, which has no user (write_uid empty).
            target.env.flush_all()
        return {'id': record.id}

    @aitool(
        input_schema={
            'model': {'type': 'string'},
            'ids': {'type': 'array', 'items': {'type': 'integer'}},
            'values': {'type': 'object', 'additionalProperties': True},
        },
        required_inputs=['model', 'ids', 'values'],
        output_schema={'ids': {'type': 'array', 'items': {'type': 'integer'}}},
        need='write',
    )
    def _bedoo_mcp_update_record(self, model, ids, values):
        target = self._bedoo_write_target(model)
        if not isinstance(ids, list) or not ids or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            raise UserError(self.env._("'ids' must be a list of record IDs."))
        records = target.browse(ids).exists()
        if len(records) != len(set(ids)):
            raise UserError(self.env._("Some of these records do not exist."))
        values = self._bedoo_write_values(model, values)
        with self.env.cr.savepoint():
            records.write(values)
            self._bedoo_check_kept(records, values)
            target.env.flush_all()  # as mcp_rw, see _bedoo_mcp_create_record
        return {'ids': records.ids}
