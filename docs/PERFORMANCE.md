# Performance

All figures are copied from `benchmarks/results/benchmark_docker.md` / `.json`, produced by
`make bench` (`benchmarks/run_benchmarks.py`). Nothing here is estimated unless it says
**extrapolated** or **NOT MEASURED**.

## 1. Environment

| Item | Value |
|---|---|
| CPU | Intel Xeon @ 2.10 GHz, 4 logical CPUs (cloud VM) |
| RAM | 15.7 GB |
| OS | Linux 6.18 x86_64, inside Docker (glibc 2.41, Debian-based `python:3.12.16-slim`) |
| Python / NumPy | CPython 3.12.16 / NumPy 2.5.5 |
| Code | commit `52f8eae`. Later commits changed documentation, configuration defaults (benchmark cases set `workers` explicitly) and lint fixes (`zip(strict=True)`, unused imports); no algorithmic change. A post-change `--quick` sanity run is reported in §6. |
| Run | 2026-12-05 18:23 UTC |

## 2. Methodology

* **Dataset:** `bondpricer.synthetic.random_universe`, seed 2026, settlement 2026-12-07, maturities
  up to 30 years, all 7 day counts, frequencies 1/2/4/12, 10% zero-coupon, 30% long front stubs, 25%
  of bonds with a 7-day ex-coupon period, half yield quotes and half clean-price quotes drawn from
  60-140 (0.3% of all bonds get a price no supported yield can reproduce and are correctly rejected). 10,000 bonds = 644,550 cash flows.
* **Isolation:** every case runs in a fresh Python process (cold caches, clean peak-RSS reading via
  `getrusage`).
* **Repeats:** 3 runs for sizes up to 10k, 1 run at 100k (runs are long and the spread at 10k was
  under 2%). The median is reported; min and max are in the table.
* **Baseline:** (a) the Decimal-34 reference engine on the same data, (b) schedule generation at the
  pre-optimisation commit `cca269c` on identical CSV input.
* **Latency:** 2,000 single-bond calls with the plan cache cleared before each call (the worst case for
  a request path), timed with `perf_counter_ns`.

## 3. Results

### Batch throughput (wall time includes planning, solving, risk and row assembly)

| Bonds | Decimal reference | Vectorised, 1 process | Vectorised, 4 processes | Speed-up vs Decimal |
|---|---|---|---|---|
| 100 | 0.178 s | 0.023 s | (serial below threshold) | 7.7x |
| 1,000 | 1.589 s | 0.244 s | (serial below threshold) | 6.5x |
| 10,000 | 15.784 s | 2.717 s | 0.906 s | 5.8x serial, 17.4x on 4 processes |
| 100,000 | NOT MEASURED | 29.457 s | 9.602 s (10,415 bonds/s) | n/a |

Scaling is close to linear: each 10x step in bonds costs 10.6-11.1x more time (serial, 100 to 100k).

### Where the time goes (10,000 bonds, serial)

| Stage | Time | Share |
|---|---|---|
| Schedule generation + packing ("plan") | 2.565 s | 94% |
| Yield solving + risk (float64 kernels, 644,550 cash flows) | 0.102 s | 4% |
| Row assembly | ~0.05 s | 2% |

The Decimal engine's pricing step on the same bonds takes ~13.2 s (its 15.78 s total minus ~2.5 s of
planning, the planning figure taken from the serial vectorised run), so the float64 kernels are
roughly **130x** faster than Decimal at pricing. End to end the gain is only 5.8x because both paths
share planning. That is why optimisation effort went into planning.

### Profiling-driven optimisation of planning (same 10,000-bond CSV)

| Revision | Median | Range |
|---|---|---|
| `cca269c` (before) | 11.767 s | 11.365-11.881 s |
| current | 1.856 s | 1.834-1.891 s |
| **Speed-up** | **6.3x** | |

cProfile on 5,000 bonds showed ~90% of batch time in schedule generation, dominated by
`calendar.monthrange` (it also computes a weekday) inside `shift_months`, plus repeated grid-index
searches per cash flow. Changes: month-length table, each grid date computed once, periods before
settlement skipped, grid index carried instead of searched, `NamedTuple` cash flows. All 200 tests and
the parity gate passed unchanged.

### Multi-process planning

3.0x on 4 processes at 10k and 3.07x at 100k (not 4x: process start-up, pickling of inputs and
the serial pricing/assembly stages). Parent peak RSS falls from 1,520 MB to 506 MB at 100k because
workers return packed arrays instead of objects.

### Parity gate cost

Re-pricing a fixed sample of 200 bonds with the Decimal engine adds 0.32 s at 1k and 0.18 s at 10k
(single runs) and does not grow with batch size; at 100k it is within run-to-run noise.

### Single-bond latency, cold cache (microseconds)

| Path | p50 | p95 | p99 | max |
|---|---|---|---|---|
| Decimal, price from yield (with full risk) | 325 | 2,194 | 2,762 | 3,902 |
| Decimal, price from clean price (yield solve + risk) | 1,162 | 7,217 | 10,382 | 11,852 |
| Vectorised, one bond | 142 | 783 | 990 | 1,177 |

The tail is driven by long monthly bonds (up to 360 cash flows). With a warm plan cache (same bond
priced again, e.g. a scenario run) planning cost disappears; that case was NOT MEASURED separately.

### Memory (peak RSS of the benchmark process)

100: 41 MB, 1k: 55 MB, 10k: 191 MB, 100k: 1,520 MB (serial) / 506 MB (4 processes, parent only;
worker RSS NOT MEASURED).

## 4. End-to-end `make run`

Sample data (31 term sheets, 31 quotes), measured with `make run` at commit `2bf1905`: **13.6 s** from an
empty Docker cache (base-image pull, NumPy install, build and run) and **1.4 s** with a warm cache.
Network speed for the pull will differ on other machines; the 3-minute limit leaves ample margin.

## 5. What was not done

* No compiled extensions (numba/Cython/Rust): planning is still pure Python.
* Concurrency under many simultaneous *requests* was not benchmarked: there is no server. Thread
  safety is tested (32 threads), not load-tested.
* Decimal reference at 100k: NOT MEASURED (it would take roughly 10x the 10k run, ~160 s, by
  extrapolation).

## 6. Post-change sanity run (commit `2bf1905`)

`run_benchmarks.py --quick` re-run in Docker after the final code changes
(`benchmarks/results/sanity_quick_2bf1905.md`): 10k serial 2.85 s (main run 2.72 s), 10k on 4
processes 1.12 s (0.91 s), Decimal reference 16.42 s (15.78 s), single-bond p50 316 µs (325 µs).
Differences of 5-20% with wider min-max spreads than the main run are consistent with a shared
cloud VM; no change was made that could affect the algorithms. The main run's figures are the ones
quoted everywhere else.

## 7. 10x throughput (1,000,000 bonds): bottlenecks and remediation

**Extrapolated** from the linear scaling above: ~96 s on 4 processes, ~295 s serial; ~15 GB peak RSS
serial (65M cash-flow objects).

| Bottleneck | Remediation | Cost / trade-off |
|---|---|---|
| Python date arithmetic in planning (94% of time) | Generate grids as arrays: month arithmetic on `datetime64[M]`, day clamping with a days-in-month table, all bonds at once | More complex code for stubs/EOM; needs a second parity test (array planner vs object planner) |
| Re-planning unchanged bonds every day | Cache schedules per term sheet; only the first period's `w` and accrued change with settlement | Cache invalidation on term-sheet amendments |
| Memory from per-cash-flow objects | Stream chunks of ~50k bonds through plan → price → write; never hold all plans | Output written incrementally; summary computed on the fly |
| Single machine CPU | Shard by bond id across workers/machines; the work is embarrassingly parallel and results are order-independent (INV12) | Orchestration and partial-failure handling |
| Last resort | Planner in Rust/C++ via a Python extension | Build complexity, two languages to maintain |
