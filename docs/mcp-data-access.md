# MCP data access layer

## Request path

```text
Analytics services / API
        ↓ generic application catalog
Configured MCP client (Streamable HTTP)
        ↓ advertised tools and structured arguments
Application MCP server
        ↓ source metadata adapter and read-only query adapter
Database
```

The reusable backend selects an MCP endpoint from `MCP_SERVER_URLS_JSON`, discovers its tools, and invokes the standardized metadata/query operations. It carries application, object, and field identifiers as opaque values returned by MCP. The backend has no schema map or table-aware branching.

## Standard MCP operations

- `list_applications`
- `list_capabilities`
- `discover_schema`
- `get_table_metadata`
- `get_column_metadata`
- `get_relationship_metadata`
- `execute_query`

Tool descriptions and input schemas are discoverable through MCP `tools/list`. Metadata values are supplied by the server. Errors use `{ok: false, error: {code, message}}`; the client converts them into a stable access error and the HTTP API maps them to structured responses.

## Query controls

The demonstration server accepts one MySQL-dialect `SELECT`, parses it, checks that referenced sources and objects belong to the selected configured application, applies a configured maximum row limit, and executes `EXPLAIN` before execution. The database account is read-only and connection/query timeouts are configured. Bound values are sent separately from the query text. Non-SELECT statements, multiple statements, unregistered applications, unknown objects, and cross-source references are rejected.

This is a demonstration boundary, not a claim of production query-governance completeness. Production deployments should put policy evaluation, principal delegation, data classification, and dialect-specific validation in a governed execution broker and require least-privilege source identities.

## Adding an MCP server

Implement the standardized operations and publish typed input schemas, then add its endpoint under a configured server identifier. The backend consumes the same client and catalog interfaces. The demo connector uses SQLAlchemy reflection and has no list of expected tables or columns. A source with a different schema works through its own server implementation/configuration without changes to backend analytics services.

The sample application servers are separate Compose services, each running the same generic connector image against one configured database. Their identifiers and addresses live in deployment configuration. They are demonstration integrations only.
