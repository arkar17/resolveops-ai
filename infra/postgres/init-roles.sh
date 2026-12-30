#!/bin/bash
# Runs once, when the database volume is first created.
# Creates two non-superuser roles:
#   resolveops_owner  owns the schema; used only by migrations and seeding
#   resolveops_app    used by the API; restricted by row-level security
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v owner_password="$OWNER_DB_PASSWORD" -v app_password="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE resolveops_owner LOGIN PASSWORD :'owner_password' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE resolveops_app LOGIN PASSWORD :'app_password' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE resolveops OWNER resolveops_owner;
SQL
