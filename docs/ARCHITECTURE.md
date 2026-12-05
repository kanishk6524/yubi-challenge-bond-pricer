# Architecture

## 1. Component diagram

```
                 +--------------------------- bondpricer (single Python package, no services) ---------------------------+
 CSV / CLI args  |                                                                                                       |
 ─────────────▶  |  cli.py ──▶ pipeline.run()                                                                            |
                 |              │                                                                                        |
                 |              ├─▶ marketdata.py   load + validate bonds / quotes / holidays / demand  ──▶ Rejection[]   |
                 |              │       └─ bond.py  FixedRateBond (validated, immutable term sheet)                       |
                 |              │       └─ daycount.py, calendars.py (convention registries)                              |
                 |              │                                                                                        |
                 |              ├─▶ parallel.plan_and_pack()  ──(N processes for big batches)──┐                         |
                 |              │       └─ schedule.build_plan()  grid, stubs, accrued, ex-coupon, exponents (Decimal)   |
                 |              │       └─ vectorized.pack()      CSR arrays: amounts, periods, owner, starts            |
                 |              │                                                                                        |
                 |              ├─▶ vectorized.py   float64 batch: prices, yield solver, risk          (fast path)       |
                 |              ├─▶ pricing.py      Decimal-34 reference: prices, yield solver, risk   (oracle path)     |
                 |              ├─▶ _parity_check   re-prices a sample with pricing.py; aborts on mismatch               |
                 |              ├─▶ elasticity.py   demand model + calibration                                           |
                 |              └─▶ writers         results.csv/json, rejections.csv, cashflows.csv, run_summary.json    |
                 +-------------------------------------------------------------------------------------------------------+
```

## 2. Components and why each exists

| Module | Responsibility | Why it exists |
|---|---|---|
| `errors.py` | Exception hierarchy with machine-readable `code` | Rejections are reported, not parsed from messages |
| `daycount.py` | 7 day-count conventions, strict name resolution | Conventions are the main source of silent mispricing; ambiguous names are refused |
| `calendars.py` | Weekend + holiday calendars, 5 business-day conventions, T+n | Payment-date adjustment and settlement lag |
| `bond.py` | `FixedRateBond` term sheet, validated in `__post_init__` | "If it exists, it is valid": downstream code never re-validates |
| `schedule.py` | Coupon grid, stubs, coupon amounts, accrued, ex-coupon, discount exponents | The only place that knows about dates; pricing works on numbers |
| `pricing.py` | Decimal (34 digits) pricing, safeguarded-Newton yield, analytic risk, finite differences | High-precision reference and single-bond API |
| `vectorized.py` | float64 CSR batch kernels, vectorised yield solver | Throughput |
| `parallel.py` | Chunked multi-process planning + packing | Profiling showed planning is the bottleneck |
| `marketdata.py` | CSV ingestion, schema/row validation, staleness, conflicts | Bad data must be rejected with a reason |
| `elasticity.py` | Iso-elastic demand model, arc elasticity, OLS calibration | "Price elasticity of demand" requirement |
| `config.py` | TOML config with validation, unknown keys rejected | Every assumption is configurable |
| `pipeline.py` | Orchestration, run-time parity check, deterministic output | One entry point for CLI, tests, benchmarks |
| `cli.py` | `run`, `price`, `generate` | One-command execution |
| `synthetic.py` | Seeded synthetic universes | Stress tests and benchmarks; labelled synthetic |

## 3. Data flow and execution sequence (`bondpricer run`)

1. `load_bonds` reads the CSV. A missing file or missing column aborts the run (exit 1). Each bad row becomes a `Rejection` (`INVALID_INPUT`, `UNSUPPORTED_CONVENTION`, ...). Duplicate `bond_id`s reject every copy.
2. `load_quotes` validates each quote against the bond set and `as_of`: offset-aware timestamps only, no future quotes, no stale quotes, unit sanity (yields as decimals, prices in (0, 1000]). The latest quote wins; equal-timestamp conflicts are rejected.
3. Settlement = `as_of` date + `settlement_days` business days on the holiday calendar.
4. `plan_and_pack` builds a `CashFlowPlan` per bond (serially, or in N processes for batches ≥ `parallel_min_bonds`) and packs them into flat arrays. Settlement before issue or on/after maturity → `INVALID_SETTLEMENT`.
5. Yield quotes are used directly. Price quotes are converted to dirty prices and solved by the vectorised safeguarded Newton. Unreachable prices → `YIELD_OUT_OF_RANGE` (never a guessed yield).
6. Risk measures for every bond in one vectorised pass.
7. **Parity gate:** an evenly spaced sample (default 200) is re-priced with the Decimal engine. If any dirty price differs by more than 1e-9 per 100 or any yield by more than 1e-10, the run fails with exit code 2 and writes nothing that could be mistaken for good results.
8. Demand fields from the per-bond or default demand model.
9. Deterministic writers: rows sorted by `bond_id`, fixed decimal formatting, no wall-clock data outside `run_summary.json`.

## 4. Module dependency structure (acyclic)

```
errors ◀── daycount ◀── bond ◀── schedule ◀── pricing ◀──────────────┐
   ▲          ▲           ▲         ▲   ▲                           │
   │       calendars ─────┘         │   └── vectorized ◀── parallel ◀┤
   │                                │                               │
   └── config ◀── marketdata ◀──────┴── elasticity ◀──────────── pipeline ◀── cli
```

`pricing`, `vectorized` and `schedule` never import I/O modules; the engine can be embedded behind an API without the CLI.

## 5. Error-handling strategy

* **Row-level problems never abort a batch.** They become `Rejection(source, row, bond_id, code, field, message)` in `rejections.csv`. 
* **File-level problems and configuration errors abort** with exit code 1 and a one-line `error [CODE]: message`.
* **Engine disagreement aborts** with exit code 2 (`ENGINE_PARITY_FAILURE`). A wrong number is worse than no number.
* No `except Exception` in the engine. Only `BondPricerError` subclasses are caught, so programming errors surface as crashes in tests instead of being reported as bad data.

## 6. Data validation strategy

Validation happens once, at the boundary, into immutable types: `FixedRateBond` (frozen dataclass), `Quote`, `EngineConfig`. Numbers are parsed from strings into `Decimal` (never via binary float) and must be finite. Each domain rule lives in one place (`bond.py`, `marketdata.py`, `config.py`) and has a test in `tests/test_validation.py`.

## 7. Concurrency strategy

* The engine is pure: plans and results are immutable, functions have no shared mutable state except `build_plan`'s `functools.lru_cache`, which is thread-safe in CPython.
* Decimal contexts are thread-local (`localcontext()` in every entry point), so concurrent callers cannot change each other's precision.
* Parallelism is process-based and only for planning (the measured bottleneck, pure Python, GIL-bound). Workers return packed NumPy arrays, not objects. `pool.map` preserves chunk order, so parallel output equals serial output byte for byte (`test_multiprocess_planning_is_identical_to_serial`).
* Below 5,000 bonds (two 2,500-bond chunks) planning stays serial: process start-up is a fixed cost that small batches cannot amortise. `workers = 0` (default) means one process per CPU.

## 8. Security considerations

* No network access, no eval, no pickle of untrusted data (process pools only pickle objects the parent created), no secrets.
* The container runs as a non-root user (uid 10001), from a digest-pinned base image, with hash-pinned dependencies.
* CSV input is treated as untrusted: numeric overflow is bounded (`MAX_FACE_VALUE`, `MAX_COUPON_RATE`, yield bounds, `MAX_TENOR_YEARS`), identifiers must match `BOND_ID_PATTERN`, and there is no formula evaluation. Untrusted strings echoed into `rejections.csv` are prefixed with `'` when they start with `=`, `+`, `-` or `@` (spreadsheet formula injection).

## 9. Trade-offs

| Decision | Alternative | Why this way |
|---|---|---|
| Two engines (Decimal + float64) with a parity gate | Decimal only / float only | Decimal is the oracle, float64 is much cheaper per cash flow (PERFORMANCE.md); the gate makes the fast path trustworthy |
| Street-convention compounding at coupon frequency, fractional first period | Continuous / simple last period (US Treasury) | One convention, documented, is consistent with ICMA and Excel; others are listed as extensions |
| Accrual on unadjusted dates, payment dates adjusted | Adjusted accrual (swap style) | Bond-market practice; keeps coupons equal |
| CSR arrays + `np.add.reduceat` | Padded 2-D matrix | No wasted memory on 100-year monthly bonds next to 1-year bills |
| CLI + files, no web UI | FastAPI service | Evaluation runs a batch; an API adds attack surface and dependencies without adding correctness (see SUBMISSION §3) |
| Process pool for planning only | Threads / numba / Rust | Threads cannot beat the GIL on pure-Python date code; a compiled extension is the next step (PERFORMANCE §7) |
