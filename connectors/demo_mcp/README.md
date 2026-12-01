# Demonstration MCP server

This connector is a reusable, separately deployed MCP server. Compose starts one configured instance per demonstration source from the same image. Each instance exposes the same Streamable HTTP contract; its demonstration default uses MySQL metadata reflection rather than an embedded table or column list.

The server accepts a `SourceAccess` implementation. `SOURCE_ACCESS_PROVIDER` selects its trusted
`module:Class` factory, so a different database adapter can implement the same MCP contract without
changing server tool definitions. `data_access:ReflectedMySQLAccess` is the demonstration default;
its MySQL-specific settings remain at this adapter boundary.

## MCP capabilities

- `list_applications`: list the source identities registered on this server.
- `list_capabilities`: enumerate the generic operations supported for a source.
- `discover_schema`: discover database objects and their columns/relationships.
- `get_table_metadata`, `get_column_metadata`, `get_relationship_metadata`: retrieve focused structural metadata.
- `execute_query`: validate, limit, explain, and execute a read-only query.

MCP `tools/list` also publishes typed tool input schemas. Metadata identifiers and structures are read from runtime database introspection. All errors use a structured `{ok: false, error: {code, message}}` response.

## Safety controls

The server accepts one MySQL-dialect `SELECT` statement. SQLGlot parses it; table references are checked against the selected configured source and reflected objects; denied functions come from configuration; result row and byte limits are applied; a database `EXPLAIN` must succeed before execution; MySQL session execution time and driver timeouts are applied. The connector account receives read-only grants to the demonstration sources. Bound values are sent separately from query text. Credentials and endpoint host allowlists are supplied through environment configuration.

This demo establishes an extensible access boundary. Production use still needs identity delegation, per-user policy enforcement, audit, data classification, and provider-specific security review.

## Tests

- `pytest test_mcp_contract.py test_separation.py` exercises the MCP protocol in process, arbitrary unrelated schemas, structured failures, and validation ordering.
- `pytest test_database_initialization.py` checks configured sources against a running initialized MySQL instance. Supply `DEMO_DATABASES`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_HOST`, and `MYSQL_PORT`.

For a local connector test environment, install `requirements-test.txt` before running the tests.

MySQL initialization scripts run only on a new data directory. See [Demo Data](../../demo-data/README.md) for initialization behavior.
