# Independent validation of the financial mathematics

Tests that only re-run the engine's own formula prove nothing. Every number below comes from a
source that does not share code with this engine.

## 1. Published reference values

| Reference | What it checks | Test |
|---|---|---|
| ISDA, *EMU and Market Conventions: Recent Developments* (1998), ACT/ACT worked examples | ACT/ACT ISDA and ACT/ACT ICMA year fractions for a regular period across a year end, a short first period, a long first period and a short final period, to 12 decimals | `test_daycount.py` |
| Hand-applied 30/360 rules (SIA, ISDA 2006 4.16(f) and (g)) | The three 30/360 variants differ exactly where the rules say (31st, end of February) | `test_daycount.py::test_thirty_360_variants_differ_where_they_should` |
| Microsoft Excel documentation, `PRICE` example | 94.63436162 for 5.75% 2017-11-15, settle 2008-02-15, yield 6.5%, 30/360 US | `test_excel_price_example_basis0` |
| Excel `YIELD` example | 6.5% from price 95.04287 (2016-11-15 maturity) | `test_excel_yield_example_basis0` |
| Excel `DURATION` / `MDURATION` examples | 5.993775 / 5.73567 for 8% 2016-01-01, yield 9%, ACT/ACT | `test_excel_duration_and_mduration_examples_basis1` |
| Excel `ACCRINT` example | 16.666667 on 1,000 face, 10%, 2008-03-01 to 2008-05-01, 30/360 | `test_excel_accrint_example_basis0` |
| Closed-form annuity formula | `C/f * (1 - v^N)/(y/f) + 100 v^N` on coupon dates, 4 bonds | `test_matches_closed_form_annuity_on_coupon_date` |
| Textbook value | 10-year 8% semi-annual at 10%: 87.5378 | `test_textbook_value_8pct_10y_at_10pct` |
| Par bond identity | coupon = yield gives clean 100 on coupon dates for 4 conventions | `test_par_bond_prices_at_par_on_coupon_dates` |
| Zero coupon closed form | `100 / (1 + y/f)^(n + w)`, Macaulay = time to maturity | `test_zero_coupon_closed_form_with_fractional_period` |
| Arc elasticity textbook example | -11/9 for (10, 100) to (12, 80) | `test_elasticity.py` |

## 2. QuantLib 1.40 cross-check (`tests/test_quantlib_crosscheck.py`)

300 random bonds per run (ACT/ACT ICMA and 30/360 Bond Basis; frequencies 1/2/4/12; short and long
front stubs; yields -1% to 30%; 1 to 30 year tenors). For each: accrued interest (1e-9), clean
price (1e-8) and implied yield from our clean price (1e-8) must match QuantLib's `FixedRateBond`,
`BondFunctions.cleanPrice` and `BondFunctions.bondYield`. 30/360 day counts are also compared
day-by-day for the US, Bond Basis and European variants over 2,400 date pairs: zero mismatches.

QuantLib is a test-only dependency; the engine does not use it.

### Documented differences (not bugs, different readings of a convention)

1. **Single-period stub bonds under ACT/ACT ICMA.** When a bond's only period is an irregular stub,
   QuantLib's `ActualActual(ISMA, schedule)` cannot infer a notional period from a two-date schedule
   and returns a different accrual. This engine applies ICMA Rule 251 (notional period ending on the
   coupon date), which the ISDA worked example for a short first period confirms. Excluded from the
   random comparison (`assume(len(coupon_periods(bond)) >= 2)`).
2. **30/360 settlement on the 29th-31st.** 30/360 is not additive around month ends. QuantLib
   measures the first discount time as `DC(start, end) - DC(start, settle)`, this engine as
   `DC(settle, end)`. On 2025-12-31 to 2026-01-01 QuantLib's time is 0 days and this engine's is 1
   day. Excluded from the random comparison for 30/360 only. Found by Hypothesis and logged in
   `AI_AUDIT_LOG.md` entry 3.

## 3. Internal consistency checks (supporting, not primary)

* Analytic duration, convexity and DV01 against central finite differences (24 combinations of
  convention and yield, including negative and 35% yields).
* Two engines (Decimal-34 and float64) agree on 1,800+ random bonds in tests and on a sample of every
  production run.
