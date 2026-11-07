.PHONY: test lint typecheck coverage example bill clean install

PYTHON ?= python3
SAMPLE ?= examples/sample_utility

install:
	$(PYTHON) -m pip install -e ".[dev]"

test:
	$(PYTHON) -m pytest -q

coverage:
	$(PYTHON) -m coverage run -m pytest -q
	$(PYTHON) -m coverage report

lint:
	$(PYTHON) -m compileall -q src tests
	$(PYTHON) -m ruff check src tests examples

typecheck:
	$(PYTHON) -m mypy

example:
	PYTHONPATH=src $(PYTHON) examples/bill_a_month.py

bill:
	PYTHONPATH=src $(PYTHON) -m shunt --data $(SAMPLE) bill --from 2026-01-01 --to 2026-01-16

feed:
	PYTHONPATH=src $(PYTHON) examples/build_sample_feed.py

clean:
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache .mypy_cache build dist *.egg-info .coverage
