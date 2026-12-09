#!/bin/sh
# Runs once, when the PostgreSQL container first initialises an empty data directory.
# Passwords come from secret files and must be 16 or more of A-Z a-z 0-9 _ - (see
# scripts/make_local_secrets.py), so no quoting is needed.
set -eu
migrator_pw=$(cat /run/secrets/db_migrator_password)
app_pw=$(cat /run/secrets/db_app_password)
for value in "$migrator_pw" "$app_pw"; do
  case "$value" in
    *[!A-Za-z0-9_-]* | "") echo "init: a database password has unsupported characters" >&2; exit 1 ;;
  esac
  [ "${#value}" -ge 16 ] || { echo "init: a database password is too short" >&2; exit 1; }
done
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v dbname="$POSTGRES_DB" -v migrator_role=medibridge_migrator -v app_role=medibridge_app \
  -v migrator_pw="$migrator_pw" -v app_pw="$app_pw" -f /opt/medibridge/roles.sql
