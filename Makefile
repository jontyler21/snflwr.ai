.PHONY: help test test-cov test-js test-e2e test-integration lint format typecheck security lock-check staging-verify update-check update-packages check

PYTHON ?= .venv/bin/python
PYTEST ?= $(PYTHON) -m pytest

help:
	@echo "snflwr.ai developer targets:"
	@echo "  make test              Run unit tests quickly (no coverage gate)"
	@echo "  make test-cov          Run full unit test suite with >=85% coverage gate"
	@echo "  make test-js           Run Parent & Admin Dashboard JS unit tests + syntax checks"
	@echo "  make test-e2e          Run headless Playwright E2E tests for Parent & Admin dashboards"
	@echo "  make test-integration  Run real PostgreSQL + Redis full-stack integration tests"
	@echo "  make lint              Run Black check, Ruff, and Pylint"
	@echo "  make format            Auto-format Python code with Black and Ruff"
	@echo "  make typecheck         Run MyPy (including strict proxy possibly-undefined gate)"
	@echo "  make security          Run Bandit security scan"
	@echo "  make lock-check        Verify requirements.lock matches requirements.txt"
	@echo "  make update-check      Check Python, website, and GitHub release updates"
	@echo "  make update-packages   Apply safe package updates + recompile lockfiles (with rollback)"
	@echo "  make staging-verify    Run live staging verification script against API_URL"
	@echo "  make check             Run all static checks + JS tests + full test suite"

test:
	$(PYTEST) tests/ --no-cov -q -m "not integration and not e2e"

test-cov:
	$(PYTEST) tests/ -m "not integration and not e2e"

test-js:
	node --test api/static/dashboard/tests/*.test.js
	for f in $$(find api/static/dashboard api/static/admin -name '*.js' -not -path '*/tests/*'); do node --check "$$f" || exit 1; done

test-e2e:
	$(PYTEST) tests/test_dashboards_e2e.py tests/test_billing_ui_e2e.py -m e2e --override-ini="addopts=" --no-cov -v

test-integration:
	$(PYTEST) tests/integration/test_postgres_redis_stack.py -m integration --override-ini="addopts=" --no-cov -v

lint:
	$(PYTHON) -m black --check api/ core/ safety/ storage/ utils/ scripts/
	$(PYTHON) -m ruff check api/ core/ safety/ storage/ utils/
	$(PYTHON) -m pylint api/ core/ safety/ storage/ utils/ scripts/ --init-hook="import sys; sys.path.insert(0, '.')" --fail-under=8.0

format:
	$(PYTHON) -m black api/ core/ safety/ storage/ utils/ scripts/
	$(PYTHON) -m ruff check --fix api/ core/ safety/ storage/ utils/

typecheck:
	$(PYTHON) -m mypy api/ core/ safety/ storage/ utils/ --ignore-missing-imports --no-strict-optional
	$(PYTHON) -m mypy scripts/ --explicit-package-bases --ignore-missing-imports --no-strict-optional
	$(PYTHON) -m mypy api/routes/ollama_proxy/ core/chat_pipeline/ --ignore-missing-imports --no-strict-optional --enable-error-code possibly-undefined

security:
	$(PYTHON) -m bandit -r api/ core/ safety/ storage/ utils/ --severity-level medium --confidence-level medium

lock-check:
	$(PYTHON) -B scripts/check_lock_sync.py

update-check:
	$(PYTHON) scripts/update_packages.py --check

update-packages:
	$(PYTHON) scripts/update_packages.py --apply --verify

staging-verify:
	$(PYTHON) scripts/staging_verify.py --api-url $${API_URL:-http://127.0.0.1:8000}

check: lock-check lint typecheck test-js test-cov
