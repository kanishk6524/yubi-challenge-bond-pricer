# One command: `make run` builds the container and prices the sample evaluation data end to end.
IMAGE      ?= yubi-bondpricer:1.0.0
TEST_IMAGE ?= yubi-bondpricer-test:1.0.0
DOCKER     ?= docker
OUT        ?= $(CURDIR)/output
PY         ?= python3
AS_OF      ?= 2026-12-04T17:00:00+05:30
BUILD_FLAGS ?=                   # e.g. --secret id=pip_cert,src=/path/ca.crt behind a TLS-intercepting proxy

.PHONY: run build test build-test bench bench-quick venv run-local test-local

run: build                       ## build + run on sample data (results in ./output)
	mkdir -p $(OUT)
	$(DOCKER) run --rm --user $$(id -u):$$(id -g) -v $(OUT):/app/output $(IMAGE)

build:
	$(DOCKER) build $(BUILD_FLAGS) --target runtime -t $(IMAGE) .

build-test:
	$(DOCKER) build $(BUILD_FLAGS) --target test -t $(TEST_IMAGE) .

test: build-test                 ## full test suite inside the pinned container
	$(DOCKER) run --rm $(TEST_IMAGE)

bench: build-test                ## full benchmark suite inside the container (~10 min on 4 cores)
	mkdir -p $(CURDIR)/benchmarks/results
	$(DOCKER) run --rm --user $$(id -u):$$(id -g) -v $(CURDIR)/benchmarks/results:/app/benchmarks/results $(TEST_IMAGE) python benchmarks/run_benchmarks.py

bench-quick: build-test
	mkdir -p $(CURDIR)/benchmarks/results
	$(DOCKER) run --rm --user $$(id -u):$$(id -g) -v $(CURDIR)/benchmarks/results:/app/benchmarks/results $(TEST_IMAGE) python benchmarks/run_benchmarks.py --quick

# ---- without Docker (Python 3.12 or 3.13) ----
venv:
	$(PY) -m venv .venv && .venv/bin/pip install --require-hashes --no-deps -r requirements-dev.lock

run-local:
	PYTHONPATH=src .venv/bin/python -m bondpricer run --bonds sample_data/bonds.csv --quotes sample_data/quotes.csv \
	  --holidays sample_data/holidays.csv --demand sample_data/demand.csv --as-of $(AS_OF) \
	  --config config/engine.toml --out output

test-local:
	.venv/bin/python -m pytest -q
