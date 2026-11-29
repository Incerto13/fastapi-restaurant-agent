#!/bin/bash
# Run the app locally in Docker on http://localhost:8082 (docker-compose.dev.yml).
#
#   ./run-docker.dev.sh              use the Cloudflare keys in app.env; asks for them if missing
#   ./run-docker.dev.sh --set-keys   ask for your Cloudflare account ID and API token again
#
# Stop it with: docker compose -f docker-compose.dev.yml down
set -euo pipefail
cd "$(dirname "$0")"
source ./keys.sh

docker compose -f docker-compose.dev.yml up --build -d
echo "running: http://localhost:8082"
echo "logs: docker compose -f docker-compose.dev.yml logs -f"
echo "stop: docker compose -f docker-compose.dev.yml down"
