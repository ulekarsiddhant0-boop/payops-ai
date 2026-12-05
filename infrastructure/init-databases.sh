#!/bin/sh
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    --set=payops_password="$PAYOPS_DB_PASSWORD" --set=ledger_password="$LEDGER_DB_PASSWORD" <<'SQL'
CREATE USER payops_app WITH PASSWORD :'payops_password';
CREATE USER payops_ledger WITH PASSWORD :'ledger_password';
CREATE DATABASE payops OWNER payops_app;
CREATE DATABASE ledger OWNER payops_ledger;
REVOKE CONNECT ON DATABASE payops FROM PUBLIC;
REVOKE CONNECT ON DATABASE ledger FROM PUBLIC;
SQL
