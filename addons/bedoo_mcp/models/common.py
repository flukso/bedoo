"""Names and limits shared by the bedoo MCP policy."""

# Context key set on a tool by mcp.server.access._run_tool for a read-only credential:
# ai.tool._execute_tool then runs it in a read-only database transaction.
READONLY_KEY = 'bedoo_mcp_readonly'
# Set for an rw credential instead: the tool's writes are flushed as its user right after
# it runs, so they are attributed to mcp_rw (write_uid, recomputed fields), not to the
# request's own environment of an auth="none" route, which has no user.
ATTRIBUTE_KEY = 'bedoo_mcp_attribute'

SCOPES = [('ro', 'Read-only'), ('rw', 'Read/write')]

# Expiry of an rw key: the default of `bin/bedoo mcp enable-write`, and the most allowed.
RW_DEFAULT_DAYS = 7
RW_MAX_DAYS = 30

# Comma-separated models the write tools may create or change records of.
WRITE_MODELS_PARAM = 'bedoo_mcp.write_models'

USER_RO_XMLID = 'bedoo_mcp.user_mcp_ro'
USER_RW_XMLID = 'bedoo_mcp.user_mcp_rw'
SCOPE_RO_XMLID = 'bedoo_mcp.ai_scope_read_only'
SERVER_RO_XMLID = 'bedoo_mcp.mcp_server_read_only'
SERVER_RW_XMLID = 'bedoo_mcp.mcp_server_write'
WRITE_TOOL_XMLIDS = ('bedoo_mcp.tool_create_record', 'bedoo_mcp.tool_update_record')

READONLY_REFUSAL = (
    "This connection is read-only: the tool tried to change data, and nothing was changed. "
    "Use the read tools, or ask an administrator for write access."
)
