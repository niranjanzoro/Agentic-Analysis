#!/bin/bash
set -euo pipefail

# Idempotent least-privilege SELECT-only grants for the demonstration databases.
# Can be run on fresh MySQL init or re-applied to an existing volume.
mysql --protocol=socket -uroot -p"${MYSQL_ROOT_PASSWORD}" <<SQL
REVOKE ALL PRIVILEGES, GRANT OPTION FROM '${MYSQL_USER}'@'%';
GRANT SELECT ON ${DEMO_CRM_DATABASE:-demo_crm}.* TO '${MYSQL_USER}'@'%';
GRANT SELECT ON ${DEMO_ERP_DATABASE:-demo_erp}.* TO '${MYSQL_USER}'@'%';
GRANT SELECT ON ${DEMO_HRMS_DATABASE:-demo_hrms}.* TO '${MYSQL_USER}'@'%';
FLUSH PRIVILEGES;
SQL
