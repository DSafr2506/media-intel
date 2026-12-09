#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
backup_dir="${1:?Usage: scripts/backup.sh /absolute/private/backup-directory}"
mkdir -p "$backup_dir"
backup_tmp="$(mktemp "$backup_dir/.media-intel.XXXXXX")"
trap 'rm -f "$backup_tmp"' EXIT
# No public URL, credential or message body is printed.
docker compose exec -T db pg_dump -U mediaintel -d mediaintel -Fc > "$backup_tmp"
docker compose exec -T db pg_restore --list < "$backup_tmp" > /dev/null
backup_final="$backup_dir/media-intel-$(date -u +%Y%m%dT%H%M%SZ).dump"
[ ! -e "$backup_final" ] || { echo 'Backup file already exists' >&2; exit 1; }
mv "$backup_tmp" "$backup_final"
echo "Backup created and archive structure checked: $backup_final"
