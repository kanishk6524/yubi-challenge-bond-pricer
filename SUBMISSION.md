**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine\
**Candidate Name:** Kanishk Kumar\
**Institution & Roll Identifier:** Vellore Institute of Technology (VIT), Vellore | 23BAI0150\
**GitHub Repository Link:** https://github.com/kanishk6524/yubi-challenge-bond-pricer\
**Target Commit Hash:** 471e9bf8aa10614d4ab861efa13847afbd6035e9

## 1. Problem Definition

Price fixed-rate bonds deterministically and at volume from term sheets and quotes: day counts, schedules, stubs, calendars, accrued, yield, risk and price elasticity of demand. Wrong conventions misprice silently, so the engine must prove correctness and reject what it cannot price.

## 2. Solution Approach with Use Case

A desk validating 100,000 end-of-day marks:
1. Supplies `bonds.csv`, `quotes.csv` (yield, clean or dirty price), holidays and optional demand parameters.
2. Runs `make run` (or `bondpricer run`).
3. Receives prices, accrued, YTM, durations, convexity, DV01 and demand response per bond, plus `rejections.csv` explaining every refused row.

Trade-offs: two engines (Decimal-34 reference, float64 batch) joined by a run-time parity gate instead of choosing speed or precision; rejection over repair; one documented yield convention over many unverified ones.

## 3. User Interface Design

CLI (`run`, `price`, `generate`), CSV/JSON outputs, exit codes (0 ok, 1 bad input, 2 parity failure). No GUI: the workload is batch. `pipeline.price_batch` has no I/O, so an API can wrap it unchanged.

## 4. System Architecture & Technical Approach

With `b = 1 + y/f`: `Dirty = Σ A_i·b^(−t_i)`, `t_i = w + n_i`, where `w = DC(settle, next)/DC(prev, next)`. Clean = Dirty − Accrued. Durations, convexity and DV01 are exact analytic derivatives, cross-checked by finite differences.

* **Schedule:** grid backward from maturity, dates computed directly (no drift); short/long front stubs; EOM; ICMA Rule 251; ex-coupon; adjusted payment dates.
* **Conventions:** seven day counts; ambiguous names (`ACT/ACT`, `30/360`) rejected.
* **Yield:** safeguarded Newton (bracket + bisection); price is monotone, so convergence is guaranteed; unreachable prices raise errors.
* **Batch:** cash flows packed CSR-style; one `np.power` pass and `np.add.reduceat`; vectorised solver.
* **Planning:** profiled at 94% of time; optimised, then parallelised across processes.
* **Elasticity:** iso-elastic `Q = Q_ref(P/P_ref)^ε`, log-log OLS calibration, demand change per basis point via duration and convexity.

## 5. Invariants, Concurrency & Edge Conditions

Seventeen automated invariants (Hypothesis, 300 random bonds each), including: clean + accrued = dirty; price strictly decreasing in yield; higher coupon, higher price; ordered unique cash flows, principal once; bounded, sign-correct accrued; solver round-trip; determinism; **numerical parity** float64 vs Decimal (1e-9 per 100, tolerance derived from float64 error bounds) enforced on every run; **boundary enforcement**: every malformed input rejected with a code.

Independent references: ISDA examples, Excel PRICE/YIELD/DURATION/ACCRINT, closed forms, 300 random bonds against QuantLib.

Adversarial tests: zero/negative/NaN/huge values, percent-vs-decimal units, 30 February, ambiguous conventions, duplicate ids, settlement on coupon/issue/maturity dates, stale, future, timezone-less and conflicting quotes, unreachable prices, −49% to 499% yields, 100-year monthly bonds.

Concurrency: pure functions, thread-local Decimal contexts; 32 threads and multi-process planning reproduce serial output exactly.

## 6. Empirical Benchmarks & Performance Metrics

Docker, Python 3.12.16, NumPy 2.5.5, 4-vCPU Xeon 2.1 GHz, 15.7 GB. Seeded synthetic bonds (≤30y, all conventions, half price-quoted), subprocess-isolated, median of 3 runs (1 at 100k).

| Bonds | Decimal reference | Vectorised 1 proc | 4 procs |
|---|---|---|---|
| 1,000 | 1.59 s | 0.24 s | – |
| 10,000 | 15.78 s | 2.72 s | 0.91 s |
| 100,000 | not measured | 29.46 s | 9.60 s |

* Pricing kernel: 0.10 s for 644,550 cash flows (~130× Decimal's pricing step).
* Profiling-driven planning optimisation: 11.77 s → 1.86 s (6.3×).
* Single-bond latency, cold cache: p50 325 µs, p95 2.2 ms, p99 2.8 ms.
* Peak RSS at 100k: 1,520 MB serial, 506 MB with 4 processes.
* Parity worst case on sample data: 3.8e-13 per 100.

## 7. Trade-Off Analysis & Scalability Limits

The parity gate buys precision assurance for 0.2–0.3 s per run. Per-cash-flow objects aid readability but cost memory. Processes beat GIL-bound threads but add start-up cost, so parallel planning starts at 5,000 bonds.

At 10× (1M bonds), extrapolated: ~96 s and ~15 GB serial. The bottleneck is Python date arithmetic. Remediation: array-based grid generation (`datetime64[M]`), schedule caching across valuation dates, chunked streaming, sharding by bond id, then a compiled planner.

Limitations: bullets, front stubs, no curve/spreads.

## 8. AI Assistance Audit Log

Tools: Claude Code (Claude Opus 5.5) for analysis, code, tests and documentation. Full log: `docs/AI_AUDIT_LOG.md`.

**Flawed logic:** the AI computed `b^(−t)` as `b^(−w)·b^(−n)`, recovering `n = int(t − w)`. Plans used 28-digit precision, so `1.26111…1 − 0.26111…1 = 0.99999…9` and `int()` returned 0: the second coupon was discounted 0.26 instead of 1.26 periods. The parity gate stopped the first run (5.41 per 100 gap). **Fix:** store `n` as an integer. Hypothesis also disproved two AI-written test assumptions (log entries 2–3).
