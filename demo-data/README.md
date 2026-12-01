# Demo data

The MySQL initialization scripts create three independent, synthetic demonstration schemas: CRM-style accounts, contacts, and opportunities; ERP-style suppliers, inventory, and purchasing; and HRMS-style organizational units, workers, and absences. They contain fictional records only. These schemas exist to exercise connector discovery and are not a canonical platform data model.

Relationships are declared as database foreign keys. The MCP connector reads tables, columns, types, primary-key status, and foreign keys from database introspection at runtime. It does not keep a table list, field list, or join map in its source.

The `02-read-grants.sh` initializer grants the connector account read-only access to the demonstration schemas. Keep credentials in `.env`; the scripts interpolate the configured account name and do not embed a password.

MySQL runs initialization scripts only when its data directory is first created. Starting with an existing persistent volume will preserve that volume and will not rerun initialization. Use an intentionally fresh development volume when you need to validate initialization; do not remove a volume that contains data you need.
