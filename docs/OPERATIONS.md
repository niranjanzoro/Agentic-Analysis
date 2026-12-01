# Operations, Backup, Restore, and Migration Runbook

## Health & Readiness Endpoints
- **Liveness**: `GET /health` returns `200 OK` when the FastAPI process is serving requests.
- **Readiness**: `GET /ready` verifies initialized persistence (`ping()`), MCP configuration, and auth configuration, returning `200 OK` (`{"status": "ready"}`) or `503 Service Unavailable` (`{"status": "not_ready"}`).

## Persistence & Migrations (`F08`)
- Set `PERSISTENCE_PROVIDER=app.providers.sqlalchemy_persistence:SQLAlchemyPersistenceProvider` and `PERSISTENCE_DSN` (e.g. `mysql+pymysql://user:pass@mysql:3306/platform` or `sqlite:///./analytics_state.db`).
- Schema initialization (`persistence_records` table) is idempotent on startup via `SQLAlchemyPersistenceProvider`.

## Backup & Restore
### SQLite (local/single-node)
- **Backup**: `sqlite3 analytics_state.db ".backup analytics_state.bak"`
- **Restore**: Stop the API process, replace `analytics_state.db` with `analytics_state.bak`, and restart.

### MySQL (Docker / production)
- **Backup**: `mysqldump -h <host> -u <admin_user> -p --single-transaction platform > platform_backup.sql`
- **Restore**: `mysql -h <host> -u <admin_user> -p platform < platform_backup.sql`
- **Least-Privilege Grants (F05)**: Re-apply read-only grants on existing volumes using:
  `./demo-data/mysql/apply-read-grants.sh`

## Rollback
1. Restore the previous database backup (`platform_backup.sql` or `analytics_state.bak`).
2. Pin the previous container image tag in `docker-compose.yml` and run `docker compose up -d`.
