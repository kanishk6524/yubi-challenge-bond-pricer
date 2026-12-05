# Assumptions (gaps in the brief and how they were closed)

The brief names the capability ("market data, complex term-sheet conventions, day-count fractions,
cash-flow schedules, price elasticity of demand") but no data formats, conventions or targets.
Each gap below was closed with a documented, configurable choice. Nothing Yubi-specific was invented.

| # | Gap | Why it matters | Choice | Where to change it |
|---|---|---|---|---|
| A1 | Instrument universe | Decides the cash-flow model | Fixed-rate bullet bonds incl. zero coupon | new instrument = new plan builder in `schedule.py` |
| A2 | Yield convention | Same price gives different yields | Street convention: compounding at coupon frequency, fractional first period by day count (ICMA; equals Excel PRICE/YIELD) | `pricing.py` / `vectorized.py` kernels |
| A3 | Fraction of current period `w` for non-ICMA conventions | 30/360, ACT/360 have no "days in period" | `w = DC(settle, next) / DC(prev, next)` with the bond's own day count, clamped to [0, 1] | `schedule._build_plan` |
| A4 | Regular coupon amount | ACT/360 and ACT/365F periods are not exactly 1/f | Regular coupon = `100 * c / f`; stub coupon = `100 * c * DC(stub)`; accrued = `100 * c * DC(start, settle)` | `schedule._build_plan` |
| A5 | Schedule direction | Determines where stubs fall | Backward from maturity; front stubs only (short or long) | `StubType` |
| A6 | Accrual vs payment dates | Business-day adjustment changes cash-flow timing | Accrue and discount on unadjusted dates; adjust payment dates for reporting | `calendars.py` |
| A7 | Holidays | Settlement and payment dates | Weekend rule from config + explicit holiday file; no built-in holiday tables (they are market data) | `sample_data/holidays.csv`, `weekend` |
| A8 | Settlement lag | Accrued interest depends on it | T+1 business days from the valuation date | `settlement_days` |
| A9 | Quote staleness | Pricing on old data | Quotes older than 24 h are rejected | `max_quote_age_hours` |
| A10 | Timestamps without time zone | Staleness and look-ahead checks become ambiguous | Rejected | `marketdata.parse_timestamp` |
| A11 | Duplicate quotes | Which one to use | Latest timestamp wins; equal-timestamp conflicts rejected | `marketdata.load_quotes` |
| A12 | Supported yield range | Distressed / negative-rate bonds | [-50%, 500%] | `yield_min`, `yield_max` |
| A13 | Units errors (5 vs 0.05) | Most common real-world input error | Coupons > 100% and yields outside the range are rejected; prices must be in (0, 1000] | `MAX_COUPON_RATE`, `max_price_pct` |
| A14 | Ex-coupon | Some markets (e.g. UK gilts) have ex-dividend periods | Optional calendar-day ex period per bond; accrued becomes negative inside it | `ex_coupon_days` column |
| A15 | Demand data | Elasticity of demand needs observations | Iso-elastic model `Q = Q_ref (P/P_ref)^e`, defaults e = -1.5, P_ref = 100, Q_ref = 1 (normalised index); per-bond parameters from `demand.csv`; OLS calibration available | `[demand]` config, `demand.csv` |
| A16 | Numerical tolerances | "Exact numerical parity" needs a number | Engines must agree to 1e-9 per 100 face and 1e-10 in yield (justification in INVARIANTS.md) | `parity_tolerance_*` |
| A17 | Maximum tenor | Validation of century bonds | 100 years | `bond.MAX_TENOR_YEARS` |
| A18 | Redemption | Bullet at par | 100% of face, overridable per bond (`redemption` column) | bonds CSV |
| A19 | Deadline | Hard cutoff | "Sunday 5:00 PM IST" read as 2026-12-06 17:00 IST, to be confirmed with the campus coordinator | n/a |

## Ambiguities in the brief itself

* The invariant examples on page 2 mention "Problem 4: zero double-fills", "Problem 7: exact numerical
  parity" and "Problem 10: compliance boundary enforcement", but only five problems are defined and
  Problem 4 is about voice-agent safety. These are read as generic examples. For this problem they
  translate to: exact numerical parity between independent implementations (vectorised vs Decimal
  engine, engine vs QuantLib/Excel), and hard boundary enforcement on inputs (rejections).
* The repository tree is named `yubi-challenge-/` with a trailing dash; the repository is named
  `yubi-challenge-bond-pricer`.
* "Dockerfile: production container definition or pinned lockfile": both are provided.
