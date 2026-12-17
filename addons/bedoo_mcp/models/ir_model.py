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
        return values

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
        record = target.create(self._bedoo_write_values(model, values))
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
        records.write(self._bedoo_write_values(model, values))
        return {'ids': records.ids}
