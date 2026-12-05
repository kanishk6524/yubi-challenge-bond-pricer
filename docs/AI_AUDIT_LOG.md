# AI Assistance Audit Log

Kept *during* development; entries are written when the event happens, not reconstructed afterwards.

## Tools used

| Tool | Model | Used for |
|---|---|---|
| Claude Code (Anthropic) | Claude Opus 5.5 (`claude-opus-5-5`) | Requirement analysis, architecture, implementation of `src/`, tests, benchmarks, documentation |
| _Candidate to complete_ | _e.g. ChatGPT, if used for the initial PDF analysis_ | _..._ |

The candidate reviewed, ran and is responsible for every submitted line. All numbers in the
documentation come from commands that were actually run (see `benchmarks/results/`).

---

## Entry 1: Decimal discount-factor bug (integer recovered from a rounded Decimal)

* **When:** first end-to-end run of the sample data, 2026-12-05.
* **AI-generated logic:** in `pricing._discount_factors` the AI wrote the optimisation
  `b**(-t) = b**(-w) * b**(-n)` and recovered the whole-period count as
  `n = int(cf.periods - w)`, with `w = periods[0] - int(periods[0])`.
* **Symptom:** the run aborted with exit code 2: the run-time parity check (vectorised float64
  engine vs Decimal reference) reported a max dirty-price gap of **5.41 per 100** and a yield
  gap of **1.15%** across 17 bonds; 4 bonds agreed exactly, which ruled out a convention error.
* **Diagnosis:** `build_plan` ran in the default 28-digit Decimal context, so
  `t = 0.2611111111111111111111111111 + 1` was stored as `1.261111111111111111111111111`
  (one digit fewer after the point). Subtracting `w` gave `0.9999999999999999999999999999`, and
  `int()` truncated it to **0**: the second coupon was discounted for 0.26 periods instead of
  1.26. The float engine, using `np.power(b, -t)` directly, was right; the "high-precision"
  engine was the wrong one. Bonds with `w = 1` or few flows were unaffected, which is why only
  some bonds diverged.
* **Fix:** `CashFlow` now stores `fraction` (w, Decimal) and `whole_periods` (n, int)
  separately; `periods` is a derived property. No code recovers an integer from a rounded
  Decimal any more. `build_plan` also runs under the same 34-digit context as the pricer.
* **Verification:** re-run of the parity probe: max |dirty diff| fell from 5.41 to ~4e-13 per
  100. Regression tests added: `tests/test_engine_parity.py` (random universes,
  both engines) and `tests/test_pricing_reference.py` (independent closed-form values).
* **Lesson:** the reference engine needs its own independent check (closed-form and external
  library values), not only parity with the fast engine. Both are now in the suite.

## Entry 2: wrong invariant bound for accrued interest (caught by property-based testing)

* **AI-generated logic:** the first draft of invariant INV6 asserted
  `|accrued| <= 1.1 * 100 * coupon_rate`, i.e. "accrued never exceeds roughly one year of coupon".
* **Symptom:** Hypothesis produced a counter-example: annual 30/360 bond issued 2000-01-01, first
  coupon 2001-02-09 with a `LONG_FRONT` stub, settling 2001-02-08: accrued 0.011028 vs bound 0.011.
* **Diagnosis:** the engine was right; the *test's* assumption was wrong. A long first coupon
  legitimately accrues for more than one year (here 397 days).
* **Fix:** the invariant now states what is actually guaranteed: accrued never exceeds the accrual
  of the whole current coupon period under the same convention (and is <= 0 when ex-coupon).

## Entry 3: incomplete scoping of the QuantLib cross-check (30/360 month-end)

* **AI-generated assumption:** restricting coupon dates to days <= 28 would remove every 30/360
  difference between this engine and QuantLib.
* **Symptom:** Hypothesis found a 1-day-to-maturity 30/360 bond settling on 31 December where the
  clean prices differed by 2.8e-6 and QuantLib's implied yield was its initial guess.
* **Diagnosis:** 30/360 is not additive around the 31st. QuantLib measures the first discount time
  as `yf(start, end) - yf(start, settle)` = 0 days here, so its price did not depend on yield; this
  engine uses `yf(settle, end)` = 1 day. Both are defensible readings; neither is a bug.
* **Fix:** the cross-check excludes 30/360 settlements on days 29-31 and the difference is
  documented in `docs/VALIDATION.md` instead of being hidden by a looser tolerance. A separate
  QuantLib parity test, also for single-stub ACT/ACT ICMA bonds, was scoped the same way and documented.

## Entry 4: "huge face value is harmless" (overflow in batch output)

* **AI-generated assumption:** while writing `tests/test_validation.py` the AI first wrote a case
  asserting that a face value of `1e400` is valid "because prices are per 100 face, so no overflow".
* **Diagnosis (on review, before it shipped):** prices are per 100, but the batch pipeline reports
  currency amounts (`dirty_value`, `dv01_value`) in float64; `float(Decimal("1e400"))` is `inf`,
  so the row would have contained infinities.
* **Fix:** `FixedRateBond` rejects `face_value > 1e15` with a clear message
  (`bond.MAX_FACE_VALUE`); the test now expects the rejection.
