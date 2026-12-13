#!/usr/bin/env bash
# Run on the chosen host from the checked-out release, with its private .env.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v docker >/dev/null
[ -f .env ] || { echo 'Create the private .env from .env.example first.' >&2; exit 1; }
docker compose config --quiet
image="$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["api"]["image"])')"
[[ "$image" =~ ^ghcr.io/.+(:[a-f0-9]{40}|@sha256:[a-f0-9]{64})$ ]] || { echo 'Set APP_IMAGE to a tested GHCR commit tag or digest.' >&2; exit 1; }
# Fail before stopping existing services if the new image cannot be downloaded.
docker compose pull api worker migrate
# Validate keys, provider and endpoint before stopping the current application.
docker compose run --rm --no-deps --entrypoint python migrate -c 'from backend.service.config import Config; Config.from_env()'
model_enabled="$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["api"]["environment"].get("MODEL_ENABLED","false").lower())')"
model_provider="$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["api"]["environment"].get("MODEL_PROVIDER","dashscope"))')"
if [ "$model_enabled" = 'true' ] && [ "$model_provider" = 'local' ]; then
  [ -s models/extraction.gguf ] || { echo 'Download and verify model weights first.' >&2; exit 1; }
  docker compose --profile models build model
fi
# Back up before any migration if PostgreSQL already exists and is running.
if docker compose ps --status running --services | grep -qx 'db'; then
  ./scripts/backup.sh "${BACKUP_DIRECTORY:?Set BACKUP_DIRECTORY outside this checkout}"
fi
docker compose stop api worker
if [ "$model_enabled" = 'true' ] && [ "$model_provider" = 'local' ]; then
  docker compose --profile models up -d model
fi
docker compose up -d db
docker compose run --rm migrate
docker compose up -d --no-build api worker proxy
for attempt in $(seq 1 60); do
  if docker compose exec -T api python -c "import os,urllib.request,urllib.parse; host=urllib.parse.urlsplit(os.environ['PUBLIC_APP_URL']).netloc; urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8000/api/health/ready',headers={'Host':host}),timeout=3)" >/dev/null 2>&1; then
    echo 'Service ready. On first installation create the administrator using the CLI.'
    exit 0
  fi
  sleep 2
done
echo 'Readiness failed; inspect api/worker logs. Do not roll back database migrations blindly.' >&2
exit 1
