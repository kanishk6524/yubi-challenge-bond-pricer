# Technical defense guide

Prepared for the live defense with Yubi's platform engineering team. Every statement here can be
checked against the code; file references are given so you can open them during the session.
Read this, then *close it* and explain each section out loud from memory.

---

## 1. Two-minute explanation

> "I built a deterministic pricing engine for fixed-rate bonds. You give it term sheets and market
> quotes (a yield, a clean price or a dirty price); it validates everything, generates the coupon
> schedule under the bond's own conventions (seven day counts, stubs, end-of-month, holidays,
> ex-coupon), and returns clean and dirty price, accrued interest, yield to maturity, Macaulay and
> modified duration, convexity, DV01 and a demand-elasticity estimate, for one bond or 100,000.
>
> It has two engines. A Decimal engine with 34 significant digits is the reference. A NumPy float64
> engine prices whole batches in a few array passes. Every run re-prices a sample with the Decimal
> engine and refuses to publish results if they disagree by more than 1e-9 per 100 of face, so speed
> never silently costs precision.
>
> Correctness is shown against sources that are not my code: ISDA's day-count examples, Excel's
> documented PRICE, YIELD and DURATION values, closed-form annuity prices and 300 random bonds per
> test run against QuantLib. Hypothesis generates random bonds to check 17 invariants such as clean
> plus accrued equals dirty and price falling as yield rises. Bad input is rejected with a reason
> code, never guessed. Profiling showed schedule generation, not discounting, was the bottleneck;
> I made it 6.3x faster and parallelised it across processes, which prices 100,000 bonds in 9.6 seconds on
> 4 cores."

## 2. Five-minute architecture walkthrough

1. **Boundary** (`marketdata.py`, `bond.py`, `config.py`): CSV rows become immutable, validated
   objects or `Rejection` records. Strings are parsed straight to `Decimal`, never through binary float.
2. **Conventions** (`daycount.py`, `calendars.py`): registries with strict names. `ACT/ACT` alone is
   rejected as ambiguous, because ICMA and ISDA give different answers.
3. **Schedule** (`schedule.py`): the coupon grid is computed backward from maturity, each date
   directly as `maturity - k*step` months so a 31st never drifts to the 30th. For one settlement date
   it produces a `CashFlowPlan`: accrued interest and each remaining cash flow with its discount
   exponent split into `w` (fraction of the current period left) and `n` (whole periods).
4. **Engines**: `pricing.py` (Decimal-34) and `vectorized.py` (float64, CSR arrays: `amounts`,
   `periods`, `owner`, `starts`; prices via `np.add.reduceat`). Both use the same safeguarded Newton
   solver for yields.
5. **Orchestration** (`pipeline.py`): plan (serial, or `parallel.py` with N processes for big
   batches) → solve yields for price quotes → risk → parity gate → demand → deterministic writers.
6. **Outputs**: `results.csv/json`, `rejections.csv`, `cashflows.csv`, `run_summary.json`. Exit
   codes: 0 ok, 1 bad input/config, 2 engine disagreement.

## 3. Mathematics you must be able to derive on a whiteboard

**Dirty price.** With yield `y` compounded `f` times a year, `b = 1 + y/f`, cash flows `A_i` and
exponents `t_i = w + n_i` in coupon periods:

    P(y) = Σ A_i · b^(−t_i)

`w = DC(settle, next) / DC(prev, next)` with the bond's day count; for ACT/ACT ICMA this is
days-to-next over days-in-period, which is exactly Excel's `DSC/E`.

**Clean price** = dirty − accrued. **Accrued** = `100 · c · DC(period start, settle)`; for ICMA the
day count is evaluated per quasi-coupon period (Rule 251), which handles stubs.

**Derivatives** (exact, not approximations):

    dP/dy   = −(1/f) Σ A_i t_i b^(−t_i−1)
    d²P/dy² = (1/f²) Σ A_i t_i (t_i+1) b^(−t_i−2)

Macaulay = `Σ (t_i/f) A_i b^(−t_i) / P` (years). Modified = `−(dP/dy)/P` = Macaulay / b.
Convexity = `(d²P/dy²)/P`. DV01 = `−dP/dy × 0.0001` per 100 face.

Why `t_i(t_i+1)`: differentiate `b^(−t−1)` again: `(−t−1) b^(−t−2) · (1/f)`.

**Yield solving.** `P(y)` is strictly decreasing and convex for positive cash flows, so the root is
unique. Newton converges quadratically near the root but can overshoot from far away; I keep a
bracket `[lo, hi]` with `P(lo) > target > P(hi)` and replace any Newton step that leaves it with
bisection. Convergence is guaranteed (bisection halves the bracket); near the root Newton converges
quadratically. If the target is outside `[P(hi_bound), P(lo_bound)]`, the price is unreachable and the
engine says so instead of returning a clamped yield.

**Elasticity.** Iso-elastic demand `Q = Q_ref (P/P_ref)^ε` has constant point elasticity ε. Price
reacts to yield as `dP/P ≈ −D_mod dy + ½ C dy²`, so `dQ/Q ≈ ε · dP/P`. Calibration: `ln Q = α + ε ln P`
is linear, so ε is the OLS slope; its standard error is `sqrt(SSE/(n−2)/Sxx)`.
Separately, the *yield elasticity of price* `(dP/P)/(dy/y) = −D_mod · y` is reported per bond.

## 4. Numerical precision decisions

* Decimal with 34 digits (IEEE 754 decimal128 precision) for the reference engine. `localcontext()`
  in every entry point, so the precision is guaranteed and thread-local.
* Integers are never recovered from rounded Decimals (`whole_periods` is stored as an `int`): that
  exact bug happened once and is entry 1 of the AI audit log.
* float64 for batch throughput. Error bound ~1.3e-11 per 100 for the longest bond; tolerance 1e-9.
* Inputs are parsed from strings; `Decimal(0.1)` would import binary noise, `Decimal("0.1")` does not.
* Output: 10 decimal places, fixed formatting, so files are byte-identical across runs.

## 5. Why these technologies

| Choice | Reason | Rejected alternative |
|---|---|---|
| Python 3.12 | Matches the candidate's strongest language; `decimal` in the stdlib; Docker image pinned by digest | C++/Rust: faster, but slower to build correctly in 17 hours and harder to defend line by line |
| `decimal` | Correctly rounded base-10 arithmetic, configurable precision | `fractions.Fraction`: exact but cannot do fractional powers `b^(−w)` |
| NumPy | Vectorised `power` + `add.reduceat` over flat arrays | pandas: heavier, no gain for pure numeric kernels; numba: extra compiled dependency |
| Process pool | Planning is pure-Python, GIL-bound | Threads (no speedup under the GIL) |
| CSV + CLI | Matches a batch evaluation, no server to secure | FastAPI service: easy to add on top of `pipeline.price_batch`, not needed to prove correctness |
| pytest + Hypothesis | Property-based tests find edge cases humans miss (they found two of my wrong assumptions) | Example-only tests |
| QuantLib (tests only) | Independent, widely used implementation | Using it in the engine (then the cross-check would be circular) |
| TOML config | `tomllib` is stdlib; comments allowed | YAML (extra dependency), env vars (no structure) |

## 6. Performance story (numbers from `benchmarks/results/benchmark_docker.md`)

* cProfile on 5,000 bonds: about 90% of time in schedule generation (`shift_months` →
  `calendar.monthrange`, which also computes a weekday), not in discounting.
* Fixes: a month-length table instead of `monthrange`, computing each grid date once, only
  generating periods after settlement, `NamedTuple` instead of frozen dataclass for cash flows.
  Measured 6.3x faster planning on 10,000 bonds (same input, baseline commit vs current).
* Planning is then parallelised across processes for ≥ 5,000 bonds: workers return packed arrays,
  not objects. About 3x on 4 cores.
* Pricing kernel itself: 0.10 s for 10,000 bonds (644,550 cash flows), 1.0 s for 100,000.
* End to end: 10,000 bonds in 2.72 s serial / 0.91 s on 4 processes; 100,000 in 29.5 s / 9.6 s.
* See `docs/PERFORMANCE.md` for the 10x plan.

## 7. Security and reliability

Non-root container, digest-pinned base, hash-pinned wheels, no network, no secrets. Untrusted
CSV: strict parsing, bounded magnitudes, identifier pattern, spreadsheet-injection escaping in echoed
strings. Reliability: fail-fast on bad files, row-level rejection, parity gate, deterministic output,
no `except Exception` in the engine.

## 8. Known limitations (say these before they are asked)

1. Fixed-rate bullets only: no floaters, inflation-linked, callable/putable, amortising bonds.
2. Front stubs only; no back stubs or explicit first/penultimate coupon dates.
3. One yield convention (street, compounding at coupon frequency). No US Treasury simple-interest
   final period, no money-market yield, no continuous compounding.
4. No curve: each bond priced from its own yield/price. No spreads (Z-, G-, I-spread, OAS).
5. Demand model is a calibratable model, not market data.
6. Holiday calendars must be supplied; none are built in.
7. Planning is still Python; 100k bonds need ~1.5 GB RAM in the serial path.

## 9. Changed requirements: how I would respond

The design isolates change: conventions in registries, dates in `schedule.py`, maths in two small
kernels, I/O in `marketdata.py`/`pipeline.py`. For any change: write the failing reference test first
(external value), implement in the narrowest module, keep both engines in parity, rerun the
property suite.

---

## 10. Interview questions with answers

**Q1. Why two engines instead of just Decimal?**
Decimal is two orders of magnitude slower on the pricing step (measured in PERFORMANCE.md)
because every operation is software arithmetic. The float64
engine is fast but could hide a bug or precision loss. The parity gate gives speed with a
precision guarantee: a sample is re-priced in Decimal on every run and the run aborts if they
differ by more than 1e-9 per 100.

**Q2. Isn't 1e-9 arbitrary?**
It is derived. Worst-case float64 summation error for 1,201 positive terms of size ≤ 100 is about
1.3e-11. 1e-9 gives two orders of headroom and is still 100,000x smaller than a 0.0001 price tick.
The measured worst case on sample data is ~4e-13.

**Q3. What is the difference between ACT/ACT ICMA and ACT/ACT ISDA?**
ISDA splits the period by calendar year: leap-year days over 366, others over 365. ICMA divides
days by `frequency × days in the reference coupon period`, so every regular period is exactly 1/f.
For 2003-11-01 to 2004-05-01: ISDA 0.497724, ICMA 0.5. The engine refuses bare `ACT/ACT`.

**Q4. And the 30/360 variants?**
30/360 US (SIA) has February end-of-month rules; Bond Basis (ISDA 4.16(f)) changes D2 from 31 to 30
only if D1 ≥ 30; 30E/360 always caps both at 30. From 2024-02-29 to 2024-03-31: US 30, Bond 32,
30E 31 days. All three were compared with QuantLib over ~2,400 date pairs: zero mismatches.

**Q5. How do you handle a stub?**
The grid is built backward from maturity. If issue falls between grid dates, the first period is
a short stub (first coupon on the next grid date) or, with `LONG_FRONT`, a long one (the grid date
after that). The stub coupon is `100 · c · DC(issue, first coupon)`; for ICMA the year fraction is
summed over the notional periods it covers, per Rule 251.

**Q6. Why generate the schedule backward?**
Maturity is the one date always on the regular grid in bond term sheets; generating backward puts
any irregularity at the front, which is market practice for most bonds. Forward generation would put
the stub just before maturity.

**Q7. What happens when settlement is on a coupon date?**
That coupon belongs to the seller. Accrued is 0, the next cash flow is the following coupon, `w = 1`.
Tested in `test_settlement_on_coupon_date_has_zero_accrued_and_excludes_that_coupon`.

**Q8. Settlement on maturity?**
Rejected (`INVALID_SETTLEMENT`): no cash flows remain, so there is no price to compute. One day
before maturity is supported and tested.

**Q9. What is an ex-coupon period and how is it priced?**
In some markets the coupon goes to whoever holds the bond N days before the coupon date. Inside
that window the buyer does not receive the next coupon, so it is removed from the cash flows and
accrued becomes negative: `−100 · c · DC(settle, coupon date)`. Clean = dirty − (negative accrued),
so clean > dirty.

**Q10. Why are payment dates adjusted but accrual is not?**
Bond-market practice: coupons accrue on the unadjusted schedule so every regular coupon is the same
amount; only the actual payment moves to a business day. Discounting uses the unadjusted grid
(street convention). Test: adjusting dates changes `payment_date` only.

**Q11. How does your yield solver guarantee convergence?**
Safeguarded Newton with a bracket. Price is monotone in yield, so the bracket always contains the
unique root; a Newton step outside it is replaced by bisection. Worst case is bisection's linear
convergence, which still reaches 1e-20 within 300 iterations; near the root Newton takes over and
converges quadratically.

**Q12. What if the price cannot be reached?**
E.g. a one-month bond quoted at 131. The engine evaluates price at both yield bounds first; if the
target is outside, it raises `YIELD_OUT_OF_RANGE` with the attainable price range. It never returns
the bound as if it were the answer.

**Q13. Why can't the yield be below −f?**
`b = 1 + y/f` must be positive or `b^(−t)` is undefined for fractional t. The engine refuses
`y ≤ −f`; the configurable floor is −50%.

**Q14. Is your duration analytic or numerical?**
Analytic, from the exact derivative of the price formula. A separate finite-difference function
computes the same quantities numerically, and tests require them to agree (duration to 1e-9).

**Q15. Why is DV01 based on the dirty price?**
Because the dirty price is what changes when yield moves; accrued interest does not depend on yield.
Durations are also on the dirty price, the standard definition.

**Q16. Where does `w` come from for 30/360 bonds?**
`DC(settle, next)/DC(prev, next)` with 30/360 days, clamped to [0, 1] because 30/360 is not
additive near month-end. For regular periods that equals Excel's basis-0 `DSC/E`, which the Excel
PRICE test confirms.

**Q17. You disagree with QuantLib in two cases. Who is right?**
Neither is a bug. (1) Single-period stubs under ACT/ACT ICMA: QuantLib cannot infer the notional
period from a two-date schedule; I follow ICMA Rule 251, confirmed by the ISDA example. (2) 30/360
settlement on the 29th-31st: QuantLib measures time as `DC(start,end) − DC(start,settle)`, I use
`DC(settle,end)`; with a non-additive day count they differ. Both are documented rather than
hidden by a loose tolerance.

**Q18. Why is the run deterministic?**
Pure functions, immutable inputs, rows sorted by id, the parity sample chosen by position not RNG,
`pool.map` preserving order, fixed-width formatting, `PYTHONHASHSEED=0`, and no timestamps in result
files. Tests compare files byte for byte across runs and with shuffled input.

**Q19. Is `lru_cache` on `build_plan` safe?**
The function is pure and its arguments are hashable immutable objects, so caching cannot change a
result (test INV10). CPython's `lru_cache` is thread-safe. The cache is bounded (65,536 plans) so it
cannot grow without limit. It helps repeated pricing of the same bond (scenarios); it does not help
a one-pass batch of distinct bonds.

**Q20. Why processes and not threads?**
Planning is pure-Python date arithmetic, which holds the GIL; threads would serialise. Processes
scale (measured ~3x on 4 cores). Workers return packed NumPy arrays; returning millions of
`CashFlow` objects would spend the gain on pickling.

**Q21. Why not parallelise small batches?**
Starting worker processes and pickling inputs is a fixed cost, and chunks are 2,500 bonds. Below
`parallel_min_bonds` (5,000, i.e. at least two chunks) the serial path is used. At 10,000 bonds the
measured gain on 4 processes is already ~3x (PERFORMANCE.md).

**Q22. What breaks at 10x (1 million bonds)?**
Memory first: by linear extrapolation from the measured 100k run (1.5 GB peak RSS serial, 6.5M
cash flows), ~65 million cash flows as Python objects would need ~15 GB in the serial path. Then
time: ~10x the measured 100k run, i.e. on the order of 100 s on 4 processes (extrapolated, not
measured). Remediation: generate schedules as arrays (vectorised month
arithmetic with `datetime64`), cache schedules per term sheet across valuation dates (they do not
change daily), stream in chunks with bounded memory, and move planning to a compiled extension.

**Q23. How would you expose this as a service?**
A thin FastAPI layer over `price_batch`, request validation through the same `FixedRateBond`, a
process pool kept warm (no per-request start-up), per-request size limits, and the parity gate on a
smaller sample. The engine has no I/O, so nothing in it changes.

**Q24. How do you know the tests are not just testing your own assumptions?**
The expected values come from ISDA, Excel's documentation, closed forms, textbooks and QuantLib.
Property tests state mathematical facts (monotonicity, identities), not implementation details. Two
test assumptions of mine were wrong and Hypothesis caught them (audit log entries 2 and 3).

**Q25. Tell me about a bug the AI introduced.**
The Decimal engine computed `b^(−t)` as `b^(−w) · b^(−n)` and recovered `n` with `int(t − w)`. Plans
were built at 28 digits, so `1.2611...1 − 0.26111...1` was `0.99999...9` and `int` gave 0: the second
coupon was discounted for 0.26 periods instead of 1.26. The parity gate stopped the first sample run
(5.41 per 100 gap). Fix: store `n` as an int; never recover integers from rounded decimals. It also
taught me the reference engine needs external validation, not just parity.

**Q26. Why is price elasticity of demand in a bond pricer, and is your model real?**
The brief lists it. Without order-book data I cannot claim real demand, so I provide a transparent
iso-elastic model with per-bond parameters, a calibration routine (log-log OLS with standard error)
and the link to rates (`dQ/Q ≈ ε · dP/P`, with dP/P from duration and convexity). The output is a
model-based "demand change per bp", clearly labelled synthetic.

**Q27. Why iso-elastic and not linear demand?**
Constant elasticity is scale-free (works for any notional), stays positive for all prices, and is
linear in logs so it can be calibrated by OLS. Linear demand can go negative and its elasticity
depends on where you are on the curve. Swapping the model means one class in `elasticity.py`.

**Q28. A quote has no time zone. Why reject it instead of assuming IST?**
Staleness and look-ahead checks are comparisons of instants; a naive time could be off by up to 14
hours. Guessing would make the check meaningless. The error tells the user exactly what to fix.

**Q29. Two quotes with the same timestamp and different prices?**
Rejected as `CONFLICTING_QUOTES`. Picking one would be arbitrary and order-dependent. Identical
duplicates are harmless and accepted.

**Q30. Why reject a 5.25 coupon instead of treating it as 5.25%?**
Because the engine cannot know which the user meant, and guessing wrong misprices silently.
Coupons above 100% and yields outside the supported range fail with a message explaining the units.

**Q31. What is your biggest correctness risk?**
Conventions I have not implemented being mistaken for ones I have, e.g. a US Treasury in its final
coupon period, where the market uses simple interest. My engine would compound; the difference is
small but real. The mitigation is honest scoping and a clear extension point (exercise E below).

**Q32. How would you price a bond off a yield curve instead of a single yield?**
Replace `b^(−t_i)` with discount factors `DF(T_i)` from the curve at each payment time. The plan
already carries every cash flow and its timing, so only the kernel changes; a Z-spread is then the
`s` solving `Σ A_i DF(T_i) e^(−s T_i) = P`, using the same safeguarded root-finder.

**Q33. What does `make run` actually do and how long does it take?**
Builds the runtime image (digest-pinned Python 3.12, hash-pinned NumPy) and runs the CLI on the
sample data, writing to `./output`. Timings are in the README; the pricing itself takes well under a
second, so the build dominates.

---

## 11. Live modification exercises

**E1. Add a day-count convention (e.g. ACT/365L or NL/365).**
Module: `daycount.py`, a subclass with `day_count` and `year_fraction`, registered in `_REGISTRY`.
If it needs the reference period (like ICMA), set `needs_reference_period = True` so
`schedule.accrual_year_fraction` splits by quasi-period. Tests: a published worked example in
`test_daycount.py`, the reversed-interval test (automatic via `supported_day_counts()`), and the
Hypothesis strategies pick it up automatically, so all 17 invariants and the engine parity run on it
for free.

**E2. Irregular back stub / explicit first coupon date.**
Module: `schedule.py`. Add `StubType.SHORT_BACK/LONG_BACK` and generate the grid forward from the
issue (or from the given first coupon date) instead of backward from maturity. The discount exponents
are still "fraction of current quasi period + whole periods" on that grid. Tests: closed-form price of
a bond with a known back stub; QuantLib with `DateGeneration.Forward`; INV5 (ordering/uniqueness).

**E3. Batch size goes from 100k to 10M.**
Bottleneck: planning time and memory. Steps: (1) stream input in chunks of e.g. 50k through
`plan_and_pack` and write results per chunk (bounded memory), (2) cache schedules by term sheet
(they are valuation-date independent apart from the first period), (3) vectorise grid generation in
NumPy month arithmetic, (4) compiled planner. Correctness preserved by INV11/INV14: chunked output
must equal the unchunked output on a 100k sample.

**E4. Malformed market data arrives (e.g. a new column, a semicolon CSV, prices in 32nds).**
Module: `marketdata.py`. Unknown extra columns are already ignored; missing required columns abort.
For 32nds (e.g. `99-16+`), add a parser in `to_decimal`-like form with its own tests
(`99-16+` = 99 + 16.5/32), and reject ambiguous strings. Each new rule gets a row in
`test_validation.py::test_bad_quotes`.

**E5. Change the yield convention (US Treasury: simple interest in the final period).**
Modules: `pricing.py` and `vectorized.py` kernels, plus a `yield_convention` field on the bond or
in config. When one cash flow remains: `P = A / (1 + w·y/f)`; derivatives `dP/dy = −A (w/f) / (1+w·y/f)²`.
Tests: Excel's PRICE uses this formula for one remaining period, so an Excel example in the final
period becomes the reference; both engines must stay in parity; INV3/INV7 still hold.

**E6. Diagnose a performance regression.**
Run `make bench-quick` and compare `plan s` vs `price s` in `benchmarks/results/benchmark_docker.md`
with the committed numbers. Then `python -m cProfile -s cumulative` on a 5,000-bond `price_batch`
(how the original bottleneck was found). Check: cache hit rates (`build_plan.cache_info()`), whether
the parallel path is active (`timings.plan_workers`), and memory (`max_rss_mb`). Fix, then rerun
the full test suite because optimisations are where parity bugs appear (audit log entry 1).
