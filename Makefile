.PHONY: help test test-cov test-js lint format typecheck security lock-check check

PYTHON ?= .venv/bin/python
PYTEST ?= $(PYTHON) -m pytest

help:
	@echo "snflwr.ai developer targets:"
	@echo "  make test        Run unit tests quickly (no coverage gate)"
	@echo "  make test-cov    Run full unit test suite with >=85% coverage gate"
	@echo "  make test-js     Run Parent & Admin Dashboard JS unit tests + syntax checks"
	@echo "  make lint        Run Black check, Ruff, and Pylint"
	@echo "  make format      Auto-format Python code with Black and Ruff"
	@echo "  make typecheck   Run MyPy (including strict proxy possibly-undefined gate)"
	@echo "  make security    Run Bandit security scan"
	@echo "  make lock-check  Verify requirements.lock matches requirements.txt"
	@echo "  make check       Run all static checks + JS tests + full test suite"

test:
	$(PYTEST) tests/ --no-cov -q -m "not integration and not e2e"

test-cov:
	$(PYTEST) tests/ -m "not integration and not e2e"

test-js:
	node --test api/static/dashboard/tests/*.test.js
	for f in $$(find api/static/dashboard api/static/admin -name '*.js' -not -path '*/tests/*'); do node --check "$$f" || exit 1; done

lint:
	$(PYTHON) -m black --check api/ core/ safety/ storage/ utils/ scripts/
	$(PYTHON) -m ruff check api/ core/ safety/ storage/ utils/
	$(PYTHON) -m pylint api/ core/ safety/ storage/ utils/ scripts/ --init-hook="import sys; sys.path.insert(0, '.')" --fail-under=8.0

format:
	$(PYTHON) -m black api/ core/ safety/ storage/ utils/ scripts/
	$(PYTHON) -m ruff check --fix api/ core/ safety/ storage/ utils/

typecheck:
	$(PYTHON) -m mypy api/ core/ safety/ storage/ utils/ --ignore-missing-imports --no-strict-optional
	$(PYTHON) -m mypy scripts/ --ignore-missing-imports --no-strict-optional
	$(PYTHON) -m mypy api/routes/ollama_proxy/ core/chat_pipeline/ --ignore-missing-imports --no-strict-optional --enable-error-code possibly-undefined

security:
	$(PYTHON) -m bandit -r api/ core/ safety/ storage/ utils/ --severity-level medium --confidence-level medium

lock-check:
	$(PYTHON) -B scripts/check_lock_sync.py

check: lock-check lint typecheck test-js test-cov
