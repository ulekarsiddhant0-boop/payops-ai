PYTHON ?= python
export PYTHONPATH := backend

.PHONY: setup dev seed test test-e2e evaluate benchmark lint build compose-up

setup:
	$(PYTHON) -m pip install -r backend/requirements-dev.txt
	npm --prefix frontend ci

dev: build
	$(PYTHON) -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000

seed:
	$(PYTHON) -m app.cli seed

test:
	$(PYTHON) -m pytest --cov=app --cov-report=term-missing
	npm --prefix frontend test

test-e2e: build
	npm --prefix frontend run test:e2e

evaluate:
	$(PYTHON) -m evaluations.run
	$(PYTHON) -m evaluations.v2

benchmark:
	$(PYTHON) scripts/benchmark.py

lint:
	$(PYTHON) -m ruff check backend evaluations scripts
	npm --prefix frontend run lint

build:
	npm --prefix frontend run build

compose-up:
	$(PYTHON) scripts/create_demo_env.py
	docker compose up --build --wait
