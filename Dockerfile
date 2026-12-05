# syntax=docker/dockerfile:1
# Reproducible build: base image pinned by digest, every Python dependency pinned
# by version AND sha256 hash (pip --require-hashes), no network access at run time.
#
# The optional `pip_cert` build secret is only for builders behind a TLS-intercepting
# proxy (pass: --secret id=pip_cert,src=/path/ca.crt). It is never stored in a layer
# and normal builds do not need it.

ARG PYTHON_IMAGE=python:3.12.16-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# ---------------------------------------------------------------- runtime image
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src
WORKDIR /app
COPY requirements.lock .
RUN --mount=type=secret,id=pip_cert,required=false \
    if [ -s /run/secrets/pip_cert ]; then export PIP_CERT=/run/secrets/pip_cert; fi; \
    pip install --require-hashes --no-deps -r requirements.lock
COPY src/ src/
COPY config/ config/
COPY sample_data/ sample_data/
RUN useradd --create-home --uid 10001 app && mkdir -p /app/output && chown -R app /app
USER app
ENTRYPOINT ["python", "-m", "bondpricer"]
CMD ["run", "--bonds", "sample_data/bonds.csv", "--quotes", "sample_data/quotes.csv", \
     "--holidays", "sample_data/holidays.csv", "--demand", "sample_data/demand.csv", \
     "--as-of", "2026-12-04T17:00:00+05:30", "--config", "config/engine.toml", "--out", "output"]

# ---------------------------------------------------------------- test image
FROM runtime AS test
USER root
COPY requirements-dev.lock .
RUN --mount=type=secret,id=pip_cert,required=false \
    if [ -s /run/secrets/pip_cert ]; then export PIP_CERT=/run/secrets/pip_cert; fi; \
    pip install --require-hashes --no-deps -r requirements-dev.lock
COPY pyproject.toml .
COPY tests/ tests/
COPY benchmarks/ benchmarks/
RUN chown -R app /app
USER app
ENTRYPOINT []
CMD ["python", "-m", "pytest", "-q"]
