# Auto-detect the compose command and install podman-compose if needed
COMPOSE_CMD := $(shell \
	if podman compose version >/dev/null 2>&1; then echo "podman compose"; \
	elif command -v podman-compose >/dev/null 2>&1; then echo "podman-compose"; \
	elif [ -f "$(CURDIR)/.venv/bin/podman-compose" ]; then echo "$(CURDIR)/.venv/bin/podman-compose"; \
	elif command -v docker-compose >/dev/null 2>&1; then echo "docker-compose"; \
	elif command -v docker >/dev/null 2>&1; then echo "docker compose"; \
	else echo ""; fi \
)

.PHONY: help docker-build docker-run docker-stop docker-clean docker-logs docker-push compose-up-chroma compose-up-postgres compose-down compose-logs compose-build postgres-up postgres-down pgadmin-up pgadmin-down pgadmin-open chroma-up chroma-down install-compose

IMAGE ?= gaia:latest

help: ## Show this help
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z_-]+:.*?##/ {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# ── Compose setup ──────────────────────────────────────────────────

install-compose: ## Install podman-compose if not present
	@if [ -z "$(COMPOSE_CMD)" ]; then \
		(pip3 install podman-compose 2>/dev/null || pip install podman-compose 2>/dev/null) && \
		echo "podman-compose installed"; \
		if [ -z "$(COMPOSE_CMD)" ]; then \
			echo "ERROR: Could not install podman-compose."; \
			echo "Install manually: pip3 install podman-compose"; \
			exit 1; \
		fi \
	fi

# ── Single container ───────────────────────────────────────────────

docker-build: ## Build the container image
	podman build -t $(IMAGE) . || docker build -t $(IMAGE) .

docker-run: ## Run the TUI (single container)
	podman run -it --rm \
		--network=host \
		-w /home/gaia \
		-e LLM_ENDPOINT=$(LLM_ENDPOINT) \
		-e GAIA_HOME=$(HOME)/.gaia \
		-v $(HOME)/.gaia:/home/gaia/data \
		-e "COLUMNS=$(shell tput cols 2>/dev/null || echo 80)" \
		-e "LINES=$(shell tput lines 2>/dev/null || echo 24)" \
		$(IMAGE) || \
	docker run -it --rm \
		--add-host=host.docker.internal:host-gateway \
		-w /home/gaia \
		-e LLM_ENDPOINT=$(LLM_ENDPOINT) \
		-e GAIA_HOME=$(HOME)/.gaia \
		-v $(HOME)/.gaia:/home/gaia/data \
		-e "COLUMNS=$(shell tput cols 2>/dev/null || echo 80)" \
		-e "LINES=$(shell tput lines 2>/dev/null || echo 24)" \
		$(IMAGE)

docker-stop: ## Stop a running container by name
	podman stop gaia-tui 2>/dev/null || docker stop gaia-tui 2>/dev/null || true

docker-clean: ## Remove the image and dangling layers
	podman rmi $(IMAGE) 2>/dev/null || docker rmi $(IMAGE) 2>/dev/null || true
	podman image prune -f 2>/dev/null || docker image prune -f

docker-logs: ## Tail logs from a named container
	podman logs -f gaia-tui 2>/dev/null || docker logs -f gaia-tui 2>/dev/null || echo "No container named 'gaia-tui' found."

docker-push: ## Push to a registry (set REGISTRY env var)
	@:$(if $(REGISTRY),,$(error Set REGISTRY=<registry>/<name>))
	podman tag $(IMAGE) $(REGISTRY) && podman push $(REGISTRY) || \
	docker tag $(IMAGE) $(REGISTRY) && docker push $(REGISTRY)

# ── Compose (separate stacks — pick one) ───────────────────────────

compose-up-chroma: install-compose ## Start Gaia + ChromaDB (chroma memory backend)
	$(COMPOSE_CMD) -f docker-compose.chroma.yml up -d

compose-up-postgres: install-compose ## Start Gaia + PostgreSQL (postgres memory backend)
	$(COMPOSE_CMD) -f docker-compose.postgres.yml up -d

compose-down: install-compose ## Stop and remove compose services
	$(COMPOSE_CMD) -f docker-compose.chroma.yml down 2>/dev/null; \
	$(COMPOSE_CMD) -f docker-compose.postgres.yml down 2>/dev/null || true

compose-logs: install-compose ## Tail compose logs (all services)
	$(COMPOSE_CMD) -f docker-compose.chroma.yml logs -f 2>/dev/null; \
	$(COMPOSE_CMD) -f docker-compose.postgres.yml logs -f 2>/dev/null || true

compose-build: install-compose ## Rebuild all compose images
	$(COMPOSE_CMD) -f docker-compose.chroma.yml build --pull 2>/dev/null; \
	$(COMPOSE_CMD) -f docker-compose.postgres.yml build --pull 2>/dev/null || true

# ── Individual services ────────────────────────────────────────────

postgres-up: install-compose ## Start PostgreSQL + pgvector only
	$(COMPOSE_CMD) -f docker-compose.postgres.yml up -d postgres

postgres-down: install-compose ## Stop PostgreSQL only
	$(COMPOSE_CMD) -f docker-compose.postgres.yml down postgres

pgadmin-up: install-compose ## Start pgAdmin (http://localhost:5050)
	$(COMPOSE_CMD) -f docker-compose.postgres.yml up -d pgadmin

pgadmin-down: install-compose ## Stop pgAdmin only
	$(COMPOSE_CMD) -f docker-compose.postgres.yml down pgadmin

pgadmin-open: install-compose ## Open pgAdmin in browser (http://localhost:5050)
	open http://localhost:5050 2>/dev/null || xdg-open http://localhost:5050 2>/dev/null || echo "Open http://localhost:5050"

chroma-up: install-compose ## Start ChromaDB only
	$(COMPOSE_CMD) -f docker-compose.chroma.yml up -d chroma

chroma-down: install-compose ## Stop ChromaDB only
	$(COMPOSE_CMD) -f docker-compose.chroma.yml down chroma
