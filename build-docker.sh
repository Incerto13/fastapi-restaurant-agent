#!/bin/bash
# Build and tag the image (docker-compose.yml), like the other portfolio apps.
# The tag is incerto13/fastapi-restaurant-agent:${ENV}-latest; ENV defaults to local.
# The k3s deploy doesn't use this: bin/k8s-build-images.sh builds from the Dockerfile.
set -euo pipefail
cd "$(dirname "$0")"

docker compose build
