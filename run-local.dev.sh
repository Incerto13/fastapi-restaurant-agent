#!/bin/bash
# Run the app with uv (no Docker) on http://localhost:8082. Ctrl-C stops it.
# --reload restarts the server whenever you save a file.
#
#   ./run-local.dev.sh              use the Cloudflare keys in app.env; asks for them if missing
#   ./run-local.dev.sh --set-keys   ask for your Cloudflare account ID and API token again
set -euo pipefail
cd "$(dirname "$0")"
source ./keys.sh

if lsof -nP -iTCP:8082 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "port 8082 is already in use:" >&2
  lsof -nP -iTCP:8082 -sTCP:LISTEN >&2
  echo "if it's the Docker container: docker compose -f docker-compose.dev.yml down" >&2
  exit 1
fi

echo "running: http://localhost:8082"
exec uv run --env-file app.env uvicorn eats.main:create_app --factory --port 8082 --reload
