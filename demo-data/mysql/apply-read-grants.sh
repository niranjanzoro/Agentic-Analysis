#!/bin/bash
set -euo pipefail

# Idempotent procedure to enforce least-privilege SELECT-only grants on an existing MySQL volume.
# Usage: MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=platform MYSQL_ROOT_PASSWORD=... ./apply-read-grants.sh
mysql -h "${MYSQL_HOST:-127.0.0.1}" -P "${MYSQL_PORT:-3306}" -uroot -p"${MYSQL_ROOT_PASSWORD}" <<SQL
REVOKE ALL PRIVILEGES, GRANT OPTION FROM '${MYSQL_USER}'@'%';
GRANT SELECT ON ${DEMO_CRM_DATABASE:-demo_crm}.* TO '${MYSQL_USER}'@'%';
GRANT SELECT ON ${DEMO_ERP_DATABASE:-demo_erp}.* TO '${MYSQL_USER}'@'%';
GRANT SELECT ON ${DEMO_HRMS_DATABASE:-demo_hrms}.* TO '${MYSQL_USER}'@'%';
FLUSH PRIVILEGES;
SQL
