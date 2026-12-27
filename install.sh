#!/usr/bin/env bash
# Meta2bAnalyst one-command installer / upgrader.
#
#   curl -fsSL https://raw.githubusercontent.com/HuangShiLab/Meta2bAnalyst/main/install.sh | bash
#
# Options:
#   --version vX.Y.Z   install a specific release (default: latest)
#   --dir PATH         install directory (default: ./meta2banalyst)
#   --offline          skip downloads; use images already loaded via `docker load`
#   --lan              serve the local network (sets M2B_BIND_ADDR=0.0.0.0)
#
# Re-running the script upgrades an existing installation. All data lives in
# docker named volumes and survives upgrades.
set -euo pipefail

REPO_RAW="https://raw.githubusercontent.com/HuangShiLab/Meta2bAnalyst"
VERSION="latest"
REF="main"
INSTALL_DIR="./meta2banalyst"
OFFLINE=0
LAN=0

while [ $# -gt 0 ]; do
  case "$1" in
    --version) VERSION="$2"; REF="$2"; shift 2 ;;
    --dir)     INSTALL_DIR="$2"; shift 2 ;;
    --offline) OFFLINE=1; shift ;;
    --lan)     LAN=1; shift ;;
    -h|--help)
      grep '^#' "$0" | sed 's/^# \{0,1\}//' | head -20; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

# ── 1. Prerequisites ────────────────────────────────────────────────────────
command -v docker >/dev/null 2>&1 || die "Docker not found. Install: https://docs.docker.com/get-docker/"
docker compose version >/dev/null 2>&1 || die "Docker Compose plugin not found. See https://docs.docker.com/compose/install/"
docker info >/dev/null 2>&1 || die "Docker daemon is not running (or current user lacks permission)."

# ── 2. Install directory ────────────────────────────────────────────────────
# Offline bundles ship compose/.env.example next to this script; install into
# the bundle directory itself rather than a fresh subdirectory.
if [ "$OFFLINE" -eq 1 ] && [ "$INSTALL_DIR" = "./meta2banalyst" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if [ -f "$SCRIPT_DIR/docker-compose.pull.yml" ]; then
    INSTALL_DIR="$SCRIPT_DIR"
    # A bundle is one release - meta2banalyst-offline-vX.Y.Z - and carries its
    # images under that tag only, so pin it unless another version was asked for.
    case "$(basename "$SCRIPT_DIR")" in
      meta2banalyst-offline-v*)
        if [ "$VERSION" = "latest" ]; then
          VERSION="$(basename "$SCRIPT_DIR" | sed 's/^meta2banalyst-offline-//')"
          REF="$VERSION"
        fi
        ;;
    esac
  fi
fi
mkdir -p "$INSTALL_DIR/sample_data"
cd "$INSTALL_DIR"
say "Installing Meta2bAnalyst ($VERSION) into $(pwd)"

COMPOSE_FILE="docker-compose.pull.yml"

# ── 3. Fetch deployment files ───────────────────────────────────────────────
if [ "$OFFLINE" -eq 0 ]; then
  if [ ! -f "$COMPOSE_FILE" ]; then
    say "Downloading compose file"
    curl -fsSL "$REPO_RAW/$REF/docker/docker-compose.pull.yml" -o "$COMPOSE_FILE" \
      || die "Failed to download compose file (check --version / network)."
  fi
  if [ ! -f .env ] && [ ! -f .env.example ]; then
    curl -fsSL "$REPO_RAW/$REF/docker/.env.example" -o .env.example \
      || die "Failed to download .env.example."
  fi
fi
[ -f "$COMPOSE_FILE" ] || die "$COMPOSE_FILE not found in $(pwd) (offline mode: copy it here first)."

# ── 4. First-run configuration ──────────────────────────────────────────────
if [ ! -f .env ]; then
  say "First run: generating .env"
  [ -f .env.example ] || die ".env.example missing."
  cp .env.example .env

  # AUTH_SECRET
  SECRET="$( (command -v openssl >/dev/null && openssl rand -hex 32) || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' )"
  # Portable in-place edit (GNU/BSD sed compatible)
  sed -i.bak "s/^AUTH_SECRET=.*/AUTH_SECRET=$SECRET/" .env && rm -f .env.bak

  # Version pin
  if [ "$VERSION" != "latest" ]; then
    sed -i.bak "s/^M2B_VERSION=.*/M2B_VERSION=$VERSION/" .env && rm -f .env.bak
  fi

  # LAN access
  if [ "$LAN" -eq 1 ]; then
    sed -i.bak "s/^M2B_BIND_ADDR=.*/M2B_BIND_ADDR=0.0.0.0/" .env && rm -f .env.bak
  fi

  # Optional LLM key (interactive only when attached to a terminal)
  if [ -t 0 ]; then
    echo ""
    echo "LLM assist (natural-language planning, interpretation, paper2agent) needs an"
    echo "OpenAI-compatible API key. Leave empty to run without LLM (fully functional)."
    printf "API key (optional, Enter to skip): "
    read -r APIKEY || true
    if [ -n "${APIKEY:-}" ]; then
      sed -i.bak "s/^KIMI_API_KEY=.*/KIMI_API_KEY=$APIKEY/" .env && rm -f .env.bak
    fi
  fi
  # Holds AUTH_SECRET and, if one was given, the API key: not for other users of this machine.
  chmod 600 .env
  say ".env created (edit it any time to change settings)"
else
  say "Existing .env found — keeping your configuration"
fi

# ── 5. Pull & start ─────────────────────────────────────────────────────────
if [ "$OFFLINE" -eq 0 ]; then
  say "Pulling images (first download is several GB — R/Bioconductor included)"
  if ! docker compose -f "$COMPOSE_FILE" --env-file .env pull; then
    warn "Image pull failed. If this is a private registry, run:"
    warn "  echo \$GITHUB_PAT | docker login ghcr.io -u YOUR_USERNAME --password-stdin"
    die "Pull failed."
  fi
  say "Starting services"
  docker compose -f "$COMPOSE_FILE" --env-file .env up -d
else
  say "Offline mode: expecting images already loaded via docker load"
  # Every image the stack needs must already be on this machine: an offline
  # host cannot fetch a missing one, and an online one would quietly download
  # it instead of using the bundle's.
  missing=""
  for image in $(docker compose -f "$COMPOSE_FILE" --env-file .env config --images 2>/dev/null | sort -u); do
    docker image inspect "$image" >/dev/null 2>&1 || missing="$missing
    - $image"
  done
  if [ -n "$missing" ]; then
    have="$(docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null \
            | grep 'meta2banalyst-' | sort -u | tr '\n' ' ')"
    die "Not loaded on this machine:$missing
Load them first, in the unpacked bundle directory:  docker load -i images.tar.gz
Meta2bAnalyst images loaded here: ${have:-none}"
  fi
  say "Starting services (version $VERSION, nothing is downloaded)"
  docker compose -f "$COMPOSE_FILE" --env-file .env up -d --pull never
fi

# ── 6. Wait for health ──────────────────────────────────────────────────────
say "Waiting for the backend to become healthy"
for i in $(seq 1 60); do
  if docker compose -f "$COMPOSE_FILE" --env-file .env ps 2>/dev/null | grep -q "backend.*healthy"; then
    break
  fi
  sleep 3
done

BIND=$(grep -E '^M2B_BIND_ADDR=' .env | cut -d= -f2)
HOST="localhost"
if [ "$BIND" = "0.0.0.0" ]; then
  HOST=""
  if command -v ip >/dev/null 2>&1; then
    HOST=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')
  fi
  if [ -z "$HOST" ] && command -v ipconfig >/dev/null 2>&1; then
    HOST=$(ipconfig getifaddr en0 2>/dev/null || true)
  fi
  if [ -z "$HOST" ] && command -v hostname >/dev/null 2>&1; then
    HOST=$(hostname -I 2>/dev/null | awk '{print $1}')
  fi
  [ -n "$HOST" ] || HOST="<this-machine-ip>"
fi

echo ""
echo "════════════════════════════════════════════════════════════════"
echo "  Meta2bAnalyst is running:  http://$HOST:8080"
echo ""
echo "  Admin password (first run only):"
echo "    docker compose -f $COMPOSE_FILE --env-file .env logs backend | grep -i -A2 admin"
echo ""
echo "  Manage:"
echo "    logs     docker compose -f $COMPOSE_FILE logs -f"
echo "    stop     docker compose -f $COMPOSE_FILE down"
echo "    upgrade  re-run this installer"
echo ""
echo "  Sample data (landmark-study collection):"
echo "    download sample-data-collections.tar.gz from the release page"
echo "    and unpack into $(pwd)/sample_data/"
echo "════════════════════════════════════════════════════════════════"
