PYTHON ?= python3
VENV ?= .venv
PIP := $(VENV)/bin/pip
PYTEST := $(VENV)/bin/pytest
UVICORN := $(VENV)/bin/uvicorn
PY := $(VENV)/bin/python

.PHONY: install run test seed clean

$(VENV)/bin/activate: requirements.txt
	$(PYTHON) -m venv $(VENV)
	$(PIP) install -r requirements.txt

install: $(VENV)/bin/activate

run: install
	$(UVICORN) app.main:app --reload --host 0.0.0.0 --port 8000

test: install
	$(PYTEST) -q

seed: install
	$(PY) scripts/seed.py

clean:
	rm -rf .pytest_cache webhooks.db
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
