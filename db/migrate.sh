#!/usr/bin/env bash
# Nakłada po kolei pliki z db/migrations, każdy tylko raz i w transakcji.
set -euo pipefail

run() { psql -X -q -v ON_ERROR_STOP=1 "$@"; }

run -c "SET client_min_messages = warning;
        CREATE TABLE IF NOT EXISTS schema_migrations (
          name text PRIMARY KEY,
          applied_at timestamptz NOT NULL DEFAULT now()
        );"

for file in /db/migrations/*.sql; do
  name=$(basename "$file")
  done_already=$(run -tA -v name="$name" <<< "SELECT 1 FROM schema_migrations WHERE name = :'name';")
  if [[ "$done_already" == "1" ]]; then
    echo "pominięto  $name"
    continue
  fi
  run --single-transaction -v name="$name" -f "$file" \
    -f <(echo "INSERT INTO schema_migrations (name) VALUES (:'name');")
  echo "nałożono   $name"
done
