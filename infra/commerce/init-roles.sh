#!/bin/bash
# Runs once, when the commerce database volume is first created.
# Creates two non-superuser roles:
#   commerce_owner  owns the tables; used only to create and fill them
#   commerce_app    used by the commerce service; can only read, restricted by row-level security
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v owner_password="$COMMERCE_OWNER_PASSWORD" -v app_password="$COMMERCE_APP_PASSWORD" <<'SQL'
CREATE ROLE commerce_owner LOGIN PASSWORD :'owner_password' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE commerce_app LOGIN PASSWORD :'app_password' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE commerce OWNER commerce_owner;
SQL
