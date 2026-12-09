#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
backup_file="${1:?Usage: scripts/verify-restore.sh /path/to/backup.dump}"
restore_db="restore_check_$(date -u +%s)_${RANDOM}"
cleanup() { docker compose exec -T db dropdb -U mediaintel --if-exists "$restore_db" >/dev/null; }
trap cleanup EXIT
docker compose exec -T db createdb -U mediaintel "$restore_db"
docker compose exec -T db pg_restore -U mediaintel -d "$restore_db" --no-owner --exit-on-error < "$backup_file"
docker compose exec -T db psql -U mediaintel -d "$restore_db" -v ON_ERROR_STOP=1 -c 'SELECT version_num FROM alembic_version; SELECT count(*) AS users FROM users; SELECT count(*) AS entries FROM entries; SELECT status,count(*) FROM outbox GROUP BY status;'
echo 'Restore verified in a separate database. Live database was not replaced.'
