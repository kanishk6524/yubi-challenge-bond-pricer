# Yubi Engineering Campus Challenge: High-Precision Bond Pricing Engine

**Problem 1: High-Precision Bond Pricing Engine.** A deterministic, high-throughput pricing engine for
fixed-rate bonds that ingests term sheets and market quotes, validates them, generates cash-flow
schedules under explicit market conventions, and returns clean/dirty prices, accrued interest, yield
to maturity, duration, convexity, DV01 and a price-elasticity-of-demand estimate, for one bond or
100,000.

```bash
make run        # builds the container and prices the sample evaluation data -> ./output/
```

## 1. Overview

* **Two engines, one answer.** A `decimal` engine with 34 significant digits is the reference; a NumPy
  float64 engine prices whole batches in a few array passes. Every run re-prices a sample with the
  reference and **aborts (exit code 2) if they differ by more than 1e-9 per 100 face**.
* **Independently validated.** ISDA day-count examples, Microsoft Excel's documented PRICE / YIELD /
  DURATION / MDURATION / ACCRINT values, closed-form annuity prices, and 300 random bonds per test run
  against QuantLib ([docs/VALIDATION.md](docs/VALIDATION.md)).
* **17 invariants** checked by property-based tests on random out-of-sample bonds
  ([docs/INVARIANTS.md](docs/INVARIANTS.md)).
* **Bad data is rejected, never guessed**: every rejected row has a code, field and message.
* **Measured performance**: 100,000 bonds (6.5M cash flows) in 9.6 s on 4 cores; profiling-driven
  6.3x speed-up of schedule generation ([docs/PERFORMANCE.md](docs/PERFORMANCE.md)).

## 2. Selected problem

Problem 1 of the five in the brief. The comparison of all five and the reasons for this choice are
in [docs/PROBLEM_SELECTION.md](docs/PROBLEM_SELECTION.md).

## 3. Architecture

```
CSV inputs ─▶ marketdata (validate) ─▶ FixedRateBond / Quote ─┐            ┌─▶ rejections.csv
                                                              ▼            │
               daycount, calendars ─▶ schedule.build_plan ─▶ parallel.plan_and_pack (1..N processes)
                                                              │
                                                              ▼
                                   vectorized (float64): yields, prices, risk ──▶ parity gate ◀── pricing (Decimal-34)
                                                              │
                                                elasticity ───┤
                                                              ▼
                               results.csv / results.json / cashflows.csv / run_summary.json
```

| Module | Role |
|---|---|
| `daycount.py` | ACT/360, ACT/365F, ACT/ACT ISDA, ACT/ACT ICMA, 30/360 US, 30/360 Bond, 30E/360 (bare `ACT/ACT`, `30/360` rejected as ambiguous) |
| `calendars.py` | Weekend + holiday calendars; Unadjusted, Following, Modified Following, Preceding, Modified Preceding; T+n |
| `bond.py` | Validated immutable term sheet |
| `schedule.py` | Coupon grid backward from maturity, short/long front stubs, EOM, accrued, ex-coupon, discount exponents |
| `pricing.py` | Decimal reference: price, safeguarded-Newton yield, analytic duration/convexity/DV01, finite differences |
| `vectorized.py` | float64 batch kernels over CSR arrays |
| `parallel.py` | Multi-process planning for large batches |
| `marketdata.py` | CSV ingestion, schema and row validation, staleness, conflicts |
| `elasticity.py` | Iso-elastic demand, arc elasticity, OLS calibration |
| `pipeline.py`, `cli.py`, `config.py` | Orchestration, CLI, TOML configuration |

Details, data flow, concurrency, error handling and trade-offs: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 4. Execution flow

1. Load and validate term sheets, quotes, holidays and demand parameters (bad rows → `rejections.csv`).
2. Settlement date = valuation date + `settlement_days` business days.
3. Build each bond's cash-flow plan (in parallel above 5,000 bonds) and pack into arrays.
4. Use yield quotes directly; solve yields for clean/dirty price quotes (unreachable prices are rejected).
5. Compute dirty/clean price, accrued, Macaulay and modified duration, convexity, DV01 in one pass.
6. Parity gate: re-price a sample with the Decimal engine; abort on disagreement.
7. Add demand-model fields; write deterministic, sorted outputs.

## 5. Technology stack

Python 3.12 (CPython), `decimal` (stdlib), NumPy 2.5.5, `tomllib` (stdlib). Tests: pytest 9.2,
Hypothesis 6.170, QuantLib 1.40 (test-only cross-check). Docker, base image pinned by digest; every
wheel pinned by sha256.

## 6. Installation

**Docker (recommended, reproducible):** Docker 23+ with BuildKit and GNU make. Nothing else.

**Without Docker:** Python 3.12 or 3.13.

```bash
make venv          # creates .venv and installs the hash-locked dev dependencies
```

## 7. One-command execution

```bash
make run
```

This is equivalent to:

```bash
docker build --target runtime -t yubi-bondpricer:1.0.0 .
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/output:/app/output" yubi-bondpricer:1.0.0
```

which prices `sample_data/` as of `2026-12-04T17:00:00+05:30` and writes `output/results.csv`,
`results.json`, `rejections.csv`, `cashflows.csv` and `run_summary.json`.

Measured on the benchmark machine (4 vCPU): `make run` from an empty Docker build cache took
**MAKE_RUN_COLD_SECONDS s** (most of it pulling the base image and installing NumPy); with the cache
warm, **MAKE_RUN_WARM_SECONDS s**. Both are well inside the 3-minute limit.

Without Docker: `make run-local`.

Other CLI commands:

```bash
# one bond, full analytics and cash-flow table
PYTHONPATH=src python -m bondpricer price --coupon-rate 0.0575 --issue-date 2007-11-15 \
  --maturity-date 2017-11-15 --day-count "30/360 US" --settlement 2008-02-15 --yield 0.065
# or from a clean price
PYTHONPATH=src python -m bondpricer price ... --clean-price 95.04287
# synthetic stress universe, then price it
PYTHONPATH=src python -m bondpricer generate --n 100000 --seed 7 --out output/synthetic
PYTHONPATH=src python -m bondpricer run --bonds output/synthetic/bonds.csv --quotes output/synthetic/quotes.csv \
  --as-of 2026-12-04T17:00:00+05:30 --out output/synthetic_results
```

Exit codes: `0` success, `1` invalid input/configuration, `2` engine parity failure.

## 8. Testing

```bash
make test          # full suite inside the pinned container (200 tests, ~1 min)
make test-local    # same suite in .venv
.venv/bin/python -m pytest -m "not slow"     # skip the 20k-bond stress test
```

| File | What it proves |
|---|---|
| `test_daycount.py` | Conventions against ISDA worked examples and hand-applied 30/360 rules |
| `test_schedule.py` | Grid without day drift, EOM, stubs, ex-coupon, settlement edge cases, business days |
| `test_pricing_reference.py` | Excel PRICE/YIELD/DURATION/MDURATION/ACCRINT, closed forms, finite differences, solver bounds |
| `test_quantlib_crosscheck.py` | 300 random bonds vs QuantLib; 30/360 day counts vs QuantLib |
| `test_invariants.py` | 10 Hypothesis properties x 300 random bonds |
| `test_engine_parity.py` | float64 engine = Decimal engine (1e-9 per 100) |
| `test_validation.py` | 55 adversarial / malformed inputs, each with its rejection code |
| `test_pipeline.py` | End to end, byte-identical reruns, input-order independence, loud parity failure, CLI |
| `test_concurrency_and_stress.py` | 32-thread and multi-process determinism, 20,000-bond stress, extreme inputs |
| `test_elasticity.py` | Demand model, arc elasticity, calibration |

## 9. Benchmarks

```bash
make bench         # full suite in the container (~10 minutes on 4 cores)
make bench-quick   # 100 / 1k / 10k only
```

Results are written to `benchmarks/results/benchmark_docker.{json,md}` (committed). Headline (4 vCPU,
Docker, Python 3.12.16):

| Bonds | Decimal reference | Vectorised, 1 process | Vectorised, 4 processes |
|---|---|---|---|
| 1,000 | 1.59 s | 0.24 s | n/a |
| 10,000 | 15.78 s | 2.72 s | 0.91 s |
| 100,000 | NOT MEASURED | 29.46 s | 9.60 s |

Single bond, cold cache: p50 325 µs, p99 2.8 ms (Decimal, from yield). Full methodology and the 10x
analysis: [docs/PERFORMANCE.md](docs/PERFORMANCE.md).

## 10. Sample input and output

`sample_data/bonds.csv` (31 term sheets: 19 priceable, 10 malformed, 2 outside their life on the settlement date) and `sample_data/quotes.csv`
(31 quotes, some stale, future-dated, conflicting or in the wrong units). See
[sample_data/README.md](sample_data/README.md) for the expected rejection of every bad row.

```csv
bond_id,face_value,coupon_rate,frequency,issue_date,maturity_date,day_count,business_day_convention,end_of_month,stub,ex_coupon_days
EURO-LONGSTUB-2032,100000,0.0310,1,2025-01-20,2032-09-15,ACT/ACT ICMA,MODIFIED_FOLLOWING,false,LONG_FRONT,0
```

`output/results.csv` (first columns):

```csv
bond_id,settlement_date,quote_type,quote_value,yield_to_maturity,clean_price,dirty_price,accrued_interest,macaulay_duration,modified_duration,convexity,dv01
CENTURY-2117,2026-12-07,YIELD,0.0480000000,0.0480000000,73.2855898646,74.9590871323,1.6734972678,20.9155290157,20.4253213044,822.7169342384,0.1531063439
CORP-BOND-2030,2026-12-07,DIRTY_PRICE,102.7500000000,0.0586635488,101.5588888889,102.7500000000,1.1911111111,3.0104139365,2.9246293677,10.5210161593,0.0300505668
```

`output/rejections.csv`:

```csv
source,row,bond_id,code,field,message
bonds,24,BAD-AMBIG-DC,UNSUPPORTED_CONVENTION,day_count,day-count 'ACT/ACT' is ambiguous: use 'ACT/ACT ICMA' or 'ACT/ACT ISDA'
bonds,26,BAD-DATE,INVALID_INPUT,issue_date,issue_date is not an ISO date (YYYY-MM-DD): '2024-02-30'
```

Prices, accrued and DV01 are per 100 of face value; `dirty_value` and `dv01_value` are in currency for
the bond's face value. Yields and rates are decimals (0.05 = 5%).

## 11. Configuration

`config/engine.toml` (unknown keys are rejected). Every default is an explicit assumption documented
in [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md).

| Key | Default | Meaning |
|---|---|---|
| `settlement_days` | 1 | T+n business days after valuation date |
| `max_quote_age_hours` | 24 | Older quotes rejected as `STALE_QUOTE` |
| `weekend` | [5, 6] | Non-business weekdays (Mon = 0) |
| `yield_min`, `yield_max` | -0.5, 5.0 | Supported yield range |
| `max_price_pct` | 1000 | Price sanity bound per 100 face |
| `engine` | vectorized | `vectorized` or `decimal` (reference only) |
| `parity_check_sample` | 200 | Bonds re-priced by the Decimal engine each run |
| `parity_tolerance_price`, `_yield` | 1e-9, 1e-10 | Gate thresholds |
| `default_elasticity`, `default_reference_price`, `default_reference_quantity` | -1.5, 100, 1 | Demand model when `demand.csv` has no row for the bond |
| `workers`, `parallel_min_bonds` | 0 (one per CPU), 5000 | Multi-process planning |
| `write_cashflows_max_bonds` | 1000 | Cash-flow file only for batches up to this size |

Input columns: `bond_id, face_value, coupon_rate, frequency, issue_date, maturity_date, day_count`
(required); `business_day_convention, end_of_month, stub, ex_coupon_days, redemption` (optional).
Quotes: `bond_id, quote_type (YIELD|CLEAN_PRICE|DIRTY_PRICE), value, timestamp` (ISO-8601 with UTC offset).

## 12. Known limitations

* Fixed-rate bullet bonds only (no floaters, inflation-linked, callable/putable, sinking-fund).
* Front stubs only; no back stubs or explicit first/penultimate coupon dates.
* One yield convention (street, compounded at coupon frequency); no US Treasury simple-interest final
  period, money-market or continuous yields.
* No yield curve or spread analytics (Z/G/I-spread, OAS).
* Accrual and discounting on unadjusted dates; ACT/360 and ACT/365F regular coupons are fixed at
  `c/f`, so accrued can slightly exceed the coupon at the end of a long ACT/360 period.
* Two documented convention differences from QuantLib (see VALIDATION.md).
* The demand model is a configurable model, not market data.
* Holiday calendars must be supplied; none are built in.
* Planning is pure Python: ~1.5 GB peak memory for 100,000 bonds in the serial path.

## Documentation

| Document | Contents |
|---|---|
| [SUBMISSION.md](SUBMISSION.md) | Technical report (≤ 800 words) |
| [docs/PROBLEM_SELECTION.md](docs/PROBLEM_SELECTION.md) | Evaluation of the five problems |
| [docs/REQUIREMENTS_TRACEABILITY.md](docs/REQUIREMENTS_TRACEABILITY.md) | Every PDF requirement mapped to evidence |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data flow, concurrency, security, trade-offs |
| [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md) | Gaps in the brief and the documented choices |
| [docs/INVARIANTS.md](docs/INVARIANTS.md) | Invariants, tests and tolerance derivations |
| [docs/VALIDATION.md](docs/VALIDATION.md) | Independent references and QuantLib cross-check |
| [docs/PERFORMANCE.md](docs/PERFORMANCE.md) | Benchmarks, profiling, 10x plan |
| [docs/AI_AUDIT_LOG.md](docs/AI_AUDIT_LOG.md) | AI tools used and the flaws they introduced |
| [docs/TECHNICAL_DEFENSE.md](docs/TECHNICAL_DEFENSE.md) | Defense preparation: walkthroughs, derivations, 33 Q&A, exercises |

### Verification commands used before submission

```bash
make test                                  # all tests in the pinned container
make run                                   # one-command run, timed
wc -w SUBMISSION.md                        # word limit
git status --porcelain                     # clean tree at the frozen commit
```
