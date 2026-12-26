# Meta2bAnalyst - Makefile

.PHONY: dev build up down stop logs test clean help

# Compose V2 ships as "docker compose"; the hyphenated standalone binary is
# optional and absent on hosts that installed only the plugin.
COMPOSE := $(shell docker compose version >/dev/null 2>&1 && echo "docker compose" || echo "docker-compose")

# Default target
help:
	@echo "Meta2bAnalyst - Available Commands"
	@echo "=================================="
	@echo "  make dev       - Start development environment (frontend + backend + redis)"
	@echo "  make build     - Build all Docker images"
	@echo "  make up        - Start production services with Docker (detached)"
	@echo "  make down      - Stop production Docker services"
	@echo "  make stop      - Stop all dev services (backend, frontend, redis)"
	@echo "  make logs      - Tail Docker Compose logs"
	@echo "  make test      - Run backend tests in the built image (the host needs no R)"
	@echo "  make clean     - Remove this project's Docker containers, network and volumes"
	@echo "  make help      - Show this message"

# Development: start frontend, backend, and redis locally
dev:
	@echo "Starting development environment..."
	@bash docker/dev.sh

# Docker: build all images
build:
	$(COMPOSE) -f docker/docker-compose.yml build

# Docker: start production services (detached)
up:
	$(COMPOSE) -f docker/docker-compose.yml up -d

# Docker: stop production services
down:
	$(COMPOSE) -f docker/docker-compose.yml down

# Stop all dev services (uses saved PID files)
stop:
	@echo "Stopping development services..."
	@if [ -f .dev_backend.pid ]; then kill $$(cat .dev_backend.pid) 2>/dev/null || true; rm -f .dev_backend.pid; fi
	@if [ -f .dev_frontend.pid ]; then kill $$(cat .dev_frontend.pid) 2>/dev/null || true; rm -f .dev_frontend.pid; fi
	@docker stop meta2b-redis 2>/dev/null || true

# Docker: tail logs
logs:
	$(COMPOSE) -f docker/docker-compose.yml logs -f

# Run backend tests. The R-dependent paths only run inside the image, so this
# is the README's containerised command rather than a host virtualenv.
test:
	@docker image inspect meta2banalyst-backend:local >/dev/null 2>&1 || { \
		echo "meta2banalyst-backend:local is not built. Build it first (about 15 minutes on the first run):"; \
		echo "  docker build -f docker/backend.Dockerfile -t meta2banalyst-backend:local ."; exit 1; }
	docker run --rm -v "$(CURDIR)/backend/app:/app/app:ro" -v "$(CURDIR)/backend/tests:/app/tests:ro" -w /app \
	  -e REDIS_URL=redis://127.0.0.1:1/0 -e CELERY_BROKER_URL=memory:// -e CELERY_RESULT_BACKEND=cache+memory:// \
	  meta2banalyst-backend:local python -m pytest tests -q -p no:cacheprovider

# Remove this project's containers, network and volumes (database and uploads).
# Deliberately no "docker system prune": that would also delete images,
# containers and build cache belonging to other projects on the machine.
clean:
	$(COMPOSE) -f docker/docker-compose.yml down -v
	@echo "This project's containers, network and volumes are removed."
	@echo "The images stay; delete them with: docker rmi meta2banalyst-backend:local meta2banalyst-frontend:local"
