# Every Python command runs through uv. `make help` lists the targets.
.DEFAULT_GOAL := help
.PHONY: help venv lint fmt test check fetch-manual parse api contract web-install web-dev web-test web-build up up-d down logs

help:  ## List targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-13s %s\n", $$1, $$2}'

venv:  ## Create .venv with the exact packages in uv.lock
	uv sync

lint:  ## Ruff lint and format check
	uv run ruff check .
	uv run ruff format --check .

fmt:  ## Ruff autofix and format
	-uv run ruff check --fix .
	uv run ruff format .

test:  ## Python tests (offline: no network, no paid calls)
	uv run pytest

check: lint test web-test web-build  ## Everything CI runs

fetch-manual:  ## The pinned TMUTCD PDF to data/manual/, SHA-256 checked [FROM=path.pdf copies a local copy]
	uv run tools/fetch_manual.py $(if $(FROM),--from "$(FROM)")

parse:  ## Parse the manual into data/parsed/ and prove it lossless (report.md) [PAGES=N-M]
	uv run tools/parse_manual.py $(if $(PAGES),--pages $(PAGES))

contract:  ## Regenerate web/src/api/contract.{schema.json,ts} from the Pydantic models
	uv run tools/export_contract.py

API_PORT ?= 8000

api:  ## The API on :8000 with reload (API_PORT moves it)
	uv run uvicorn --factory tmutcd_navigator.api.app:create_app --reload --port $(API_PORT)

web-install:  ## Install the web UI's exact packages (package-lock.json)
	cd web && npm ci --no-audit --no-fund

web-dev: web-install  ## Web UI dev server on :5173, /api proxied to make api (same API_PORT)
	cd web && API_PORT=$(API_PORT) npm run dev

web-test: web-install  ## Web UI tests (Vitest)
	cd web && npm test

web-build: web-install  ## Type-check and build the web UI into web/dist
	cd web && npm run build

up:  ## Build and run both containers in the foreground: http://localhost:8088 (Ctrl-C stops)
	ENV_FILE="$(ENV_FILE)" docker compose up --build

up-d:  ## The same, in the background
	ENV_FILE="$(ENV_FILE)" docker compose up --build -d --wait

down:  ## Stop and remove the containers
	docker compose down

logs:  ## Follow both containers' logs
	docker compose logs -f
