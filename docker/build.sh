#!/bin/bash
# Meta2bAnalyst - One-command build and start script
# Usage: ./build.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

echo "🐳 Meta2bAnalyst Docker Build & Start"
echo "======================================"
echo ""

cd "$PROJECT_DIR"

# Compose V2 ships as "docker compose"; the hyphenated standalone binary is
# optional and absent on hosts that installed only the plugin.
if docker compose version >/dev/null 2>&1; then
  COMPOSE="docker compose"
else
  COMPOSE="docker-compose"
fi

# Ensure uploads directory exists
mkdir -p backend/uploads backend/logs

if [ ! -f docker/.env ]; then
  echo "⚠️  docker/.env not found: logins will not survive a restart."
  echo "   cp docker/.env.example docker/.env   and set AUTH_SECRET (openssl rand -hex 32)"
  echo ""
fi

# Build and start all services
echo "📦 Building and starting services..."
$COMPOSE -f docker/docker-compose.yml up --build -d

echo ""
echo "✅ Services started!"
echo ""
echo "  Frontend: http://localhost:8080"
echo "  Backend API: http://localhost:8000"
echo "  API Docs: http://localhost:8000/docs"
echo ""
echo "  First admin account: ADMIN_PASSWORD from docker/.env, or a random password"
echo "  printed once in the backend log:"
echo "    $COMPOSE -f docker/docker-compose.yml logs backend | grep -i admin"
echo ""
echo "Useful commands:"
echo "  Logs:     $COMPOSE -f docker/docker-compose.yml logs -f"
echo "  Stop:     $COMPOSE -f docker/docker-compose.yml down"
echo "  Restart:  $COMPOSE -f docker/docker-compose.yml restart"
