#!/usr/bin/env bash
set -euo pipefail

# AcceptIQ v2.0 - AWS EC2 Zero-Spend Production Deployment
# Target Region: ap-southeast-2 (Sydney)
# Co-located with your configured Supabase project

echo "=== AcceptIQ v2.0 AWS Production Deployment ==="

ENV_FILE=".env.production"
if [[ ! -f "$ENV_FILE" ]]; then
    echo "ERROR: $ENV_FILE not found."
    echo "Please copy .env.production.example to .env.production and fill in your Supabase credentials."
    exit 1
fi

# Verify required environment variables are set
source "$ENV_FILE"
: "${SUPABASE_URL:?SUPABASE_URL is required in $ENV_FILE}"
: "${SUPABASE_ANON_KEY:?SUPABASE_ANON_KEY is required in $ENV_FILE}"
: "${RUNTIME_DATABASE_URL:?RUNTIME_DATABASE_URL is required in $ENV_FILE}"
: "${SECRET_KEY:?SECRET_KEY is required in $ENV_FILE}"
: "${FRONTEND_HOST:?FRONTEND_HOST is required in $ENV_FILE}"

echo "[1/4] Checking Docker and Compose..."
docker --version
docker compose version

echo "[2/4] Building production containers..."
docker compose --env-file "$ENV_FILE" -f docker-compose.prod.supabase.yml build

echo "[3/4] Starting AcceptIQ production services..."
docker compose --env-file "$ENV_FILE" -f docker-compose.prod.supabase.yml up -d --remove-orphans

echo "[4/4] Verifying health..."
sleep 5
for i in {1..12}; do
    if docker compose --env-file "$ENV_FILE" -f docker-compose.prod.supabase.yml ps backend | grep -q "healthy"; then
        echo "AcceptIQ backend is HEALTHY!"
        break
    fi
    echo "Waiting for healthcheck... ($i/12)"
    sleep 5
done

echo ""
echo "=== Deployment Complete ==="
echo "Access AcceptIQ at: ${FRONTEND_HOST}"
echo "Supabase Region: ap-southeast-2 (Sydney)"
