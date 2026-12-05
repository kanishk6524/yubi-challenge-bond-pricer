# System invariants and how each is proven

Every invariant has at least one automated test. "Random" means Hypothesis-generated bonds
(`tests/strategies.py`): all 7 day counts, frequencies 1/2/4/12, issue dates 1995-2035, tenors up to
60 years, coupons 0-25%, face values 1 to 1e9, every business-day convention, EOM on/off, short/long
stubs, ex-coupon 0-14 days, yields -20% to 150%. Each property runs on 300 random cases per test run.

| ID | Invariant | Tolerance | Test |
|---|---|---|---|
| INV1 | A valid bond at a supported yield has finite, positive dirty price, DV01 and convexity | exact | `test_invariants.py::test_INV1_*` |
| INV2 | clean + accrued = dirty | 1e-28 relative (Decimal-34) | `test_INV2_*`, pipeline rows to 1e-9 |
| INV3 | Price strictly decreasing in yield (all cash flows positive) | strict | `test_INV3_*` |
| INV4 | Higher coupon gives a higher price, all else equal; equal when no coupon remains | strict | `test_INV4_*` |
| INV5 | Cash flows strictly after settlement, strictly increasing dates, no duplicates, principal exactly once at maturity, exponents one grid step apart, `0 <= w <= 1` | exact | `test_INV5_*`, `test_schedule.py` |
| INV6 | Accrued >= 0 (<= 0 when ex-coupon), zero on the period start, never above the full period's accrual | 1e-28 | `test_INV6_*` |
| INV7 | Yield solver round trip: price(yield(price)) = price | 1e-20 per 100 | `test_INV7_*`, `test_yield_round_trip` |
| INV8 | Modified duration x (1 + y/f) = Macaulay; 0 < Macaulay <= time to last cash flow | 1e-25 relative | `test_INV8_*` |
| INV9 | Price per 100 independent of face value | exact | `test_INV9_*` |
| INV10 | Same input, same output (no hidden state, cache does not change results) | exact | `test_INV10_*`, `test_output_is_byte_identical_across_runs` |
| INV11 | **Exact numerical parity**: vectorised float64 engine = Decimal reference | 1e-9 per 100 price, 1e-10 yield | `test_engine_parity.py` + run-time gate in every run |
| INV12 | Output independent of input order | exact | `test_batch_result_is_independent_of_input_order` |
| INV13 | **Boundary enforcement**: every malformed or out-of-range input is rejected with a code and is never priced | exact | `test_validation.py` (55 cases), `test_sample_run_prices_valid_bonds_and_rejects_every_bad_row` |
| INV14 | Multi-process planning output = serial output | exact | `test_multiprocess_planning_is_identical_to_serial` |
| INV15 | Thread safety: 32 threads reproduce serial results exactly | exact | `test_thread_safety_of_decimal_engine_and_plan_cache` |
| INV16 | Analytic risk = central finite differences | dur 1e-9, conv 1e-5, DV01 1e-11 | `test_analytic_risk_matches_finite_differences` |
| INV17 | An unreachable price never produces a yield | exact | `test_unreachable_price_raises`, `test_out_of_range_prices_flagged_not_guessed` |

## Tolerance justification

* **Decimal engine (34 significant digits).** Prices are O(100), so one unit in the last place is
  ~1e-32. A bond has at most 1,201 cash flows; summation and power errors stay below ~1e-29. Tests
  use 1e-25 to 1e-28, i.e. a few thousand ulps of headroom, and still detect any real logic error
  (the smallest meaningful price difference, one day of accrual on a 0.01% coupon, is ~3e-5).
* **float64 engine.** Machine epsilon 2.2e-16 (unit roundoff 1.1e-16). For n positive terms the summation error is bounded by
  about `n * eps * sum`: `1,201 * 1.1e-16 * 100 = 1.3e-11`. `np.power` adds about 1 ulp per term.
  The parity tolerance 1e-9 per 100 leaves two orders of magnitude of headroom and is still five
  orders tighter than a 0.0001 price tick. Measured worst case on the sample data: 3.8e-13.
* **Yields.** The float solver stops when the bracket is narrower than 1e-15; near a 5% yield the
  float64 spacing is ~7e-18. Parity tolerance 1e-10 (0.000001 bp).
* **Finite differences.** Central differences have truncation error O(h^2 * P'''). With h = 1e-7 the
  truncation error is ~1e-14 relative, and Decimal-34 rounding of `(P(y-h) - P(y+h)) / 2h` is
  ~1e-34 / 1e-7 = 1e-27, so the tolerances are dominated by neither.
* **External references.** Excel's documented values are printed to 6-8 decimals, so tests compare at
  that precision. QuantLib comparisons use 1e-9 (accrued), 1e-8 (clean) and 1e-8 (yield) because
  QuantLib computes in double precision and its yield solver accuracy is set to 1e-14 on price.
