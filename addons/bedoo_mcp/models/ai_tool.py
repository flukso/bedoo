import json
import logging

from psycopg2.errors import ReadOnlySqlTransaction

from odoo import models
from odoo.exceptions import UserError

from .common import ATTRIBUTE_KEY, READONLY_KEY, READONLY_REFUSAL

_logger = logging.getLogger(__name__)


class AiTool(models.Model):
    _inherit = 'ai.tool'

    def _execute_tool(self, *args, record=None, **kwargs):
        if self.env.context.get(READONLY_KEY):
            return self._bedoo_execute_readonly(args, record, kwargs)
        result = super()._execute_tool(*args, record=record, **kwargs)
        if self.env.context.get(ATTRIBUTE_KEY):
            self.env.flush_all()
        return result

    def _bedoo_execute_readonly(self, args, record, kwargs):
        """Run the tool in a read-only PostgreSQL transaction, whatever it does.

        The tool gets an environment of the same user, context and superuser flag on a
        cursor of its own, opened with ``readonly=True``: PostgreSQL refuses any write on
        it (``ReadOnlySqlTransaction``), whether the tool uses ``sudo()``, raw SQL, or
        leaves its writes in the ORM cache (flushed here, before the cursor is dropped).
        That cursor is never committed.

        The request's own cursor, which keeps the call log, is made read-only as well
        while the tool runs (``SET TRANSACTION READ ONLY`` in a savepoint), so a tool
        that reaches for ``odoo.http.request.env`` cannot write either; rolling back the
        savepoint makes it read/write again for the log, and also drops anything the
        tool left in that cursor's ORM cache.

        The answer is copied to plain JSON data while the read-only cursor is open:
        records of that cursor must not outlive it.
        """
        main_cr = self.env.cr
        # Flushing savepoint: the request's pending writes go first, and a rollback
        # restores the ORM state as it was before the tool.
        guard = main_cr.savepoint()
        ro_cr = None
        try:
            main_cr.execute('SET TRANSACTION READ ONLY')
            ro_cr = self.env.registry.cursor(readonly=True)
            ro_env = self.env(cr=ro_cr)
            tool = self.with_env(ro_env)
            if record is not None:
                record = record.with_env(ro_env)
            result = super(AiTool, tool)._execute_tool(*args, record=record, **kwargs)
            # Writes the tool left in the caches reach PostgreSQL here, and fail.
            ro_env.flush_all()
            main_cr.flush()
            return json.loads(json.dumps(result))
        except ReadOnlySqlTransaction:
            _logger.warning("bedoo_mcp: tool %s tried to write through a read-only MCP credential", self.name)
            raise UserError(READONLY_REFUSAL) from None
        finally:
            if ro_cr is not None:
                ro_cr.rollback()
                ro_cr.close()
            guard.close(rollback=True)
