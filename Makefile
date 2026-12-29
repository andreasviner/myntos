# Convenience targets. On Windows without make, run the underlying commands
# directly; they are listed in README.md.

.PHONY: help backend frontend timelister ansatt test lint format

MYNTOS_BACKGROUND_TASKS ?= never

help:
	@echo "Targets: backend frontend timelister ansatt test lint format"

backend:
	cd backend && MYNTOS_BACKGROUND_TASKS=$(MYNTOS_BACKGROUND_TASKS) uv run uvicorn myntos.main:app --reload --port 8000

frontend:
	cd frontend && pnpm dev

timelister:
	cd timelister && pnpm dev

ansatt:
	cd ansatt && pnpm dev

test:
	cd backend && uv run pytest
	cd frontend && pnpm test && pnpm test:workers
	cd timelister && pnpm test
	cd ansatt && pnpm test

lint:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy src tests
	cd frontend && pnpm check && pnpm check:workers && pnpm build && pnpm check:seo && pnpm check:i18n --strict
	cd timelister && pnpm check:shared && pnpm check && pnpm build && pnpm check:i18n
	cd ansatt && pnpm check:shared && pnpm check && pnpm build && pnpm check:i18n

format:
	cd backend && uv run ruff check --fix . && uv run ruff format .
