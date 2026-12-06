.PHONY: setup run test lint benchmark reset-demo down

UV ?= uv
COMPOSE ?= docker compose

setup:
	$(UV) sync
	@if [ -d frontend ]; then cd frontend && npm ci; fi
	@if [ ! -f .env ]; then cp .env.example .env; fi

run:
	$(COMPOSE) up -d --build
	$(UV) run python scripts/smoke_demo.py --api-url http://localhost:8000/api/v1 --web-url http://localhost:5173

test:
	$(UV) run pytest -v

lint:
	$(UV) run ruff check src backend tests scripts
	$(UV) run mypy src backend
	@if [ -d frontend ] && [ -f frontend/package.json ]; then cd frontend && npm run lint; fi

benchmark:
	$(UV) run python scripts/run_benchmark.py --profile $${PROFILE:-steady}

reset-demo:
	$(UV) run python scripts/seed_demo.py --reset

down:
	$(COMPOSE) down
