# Problem selection

Source: *Yubi Engineering Campus Challenge: Guidelines & Protocol* (4 pages), page 1 lists five problems.

## Comparative evaluation

Scores are 1 (weak) to 5 (strong) for *this candidate, this deadline* (about 17 hours from start
to the Sunday 5:00 PM IST cutoff), not for the problems in the abstract.

| Criterion | P1 Bond pricing | P2 Illiquid valuation | P3 Market making | P4 Voice-agent safety | P5 Portfolio mgmt |
|---|---|---|---|---|---|
| Verifiable ground truth (35% weight on correctness) | **5**: closed forms, published examples, QuantLib | 2: no labelled prices for illiquid bonds | 2: PnL depends on the opponent | 3: policy rules testable, but no call data | 3: compliance testable, returns are not |
| Feasibility in ~17 h | **5** | 3 | 2 (simulator + agent + tournament) | 2 (needs transcripts/ASR/LLM) | 2 (50 accounts x 2 years of simulation) |
| Mathematical depth | 4 (day counts, yield solving, risk, elasticity) | 5 (Bayesian / conformal inference) | 5 (inventory control, adverse selection) | 2 | 4 |
| Invariant testability | **5** (clean + accrued = dirty, monotonicity, parity) | 3 (calibration coverage) | 3 (inventory limits) | 4 | 4 (compliance boundary) |
| Benchmarkability | **5** (latency, throughput, scaling) | 3 | 3 | 3 | 2 |
| Out-of-sample generalisation | 5 (any valid term sheet) | 2 (needs data we do not have) | 2 (unknown opponents) | 3 | 3 |
| Fabrication risk (inventing data/APIs) | **low**: conventions are public | high: no real illiquid-bond data | medium: synthetic order flow | high: no real call corpus | medium |
| Fit with background (Python/SQL, validation, trader vs reference price checks) | **5** | 3 | 2 | 3 | 3 |
| Live-defense suitability | 5: every line derivable on a whiteboard | 3 | 3 | 3 | 3 |

## Decision: Problem 1, High-Precision Bond Pricing Engine

**Why it is the strongest choice.** It is the only problem where correctness can be proven against
references that do not come from the candidate's own code (ISDA/ICMA day-count examples, Microsoft
Excel's documented PRICE/YIELD/DURATION values, closed-form annuity prices, and the QuantLib library).
That maps directly onto the 35% "Correctness & System Invariants" weight. It also matches the
candidate's real experience with price validation, exception reporting and automation, without
pretending to trading-desk expertise.

**Why the alternatives are less suitable here.**
* **P2** needs real transaction data to calibrate confidence intervals; with only synthetic data the
  "rigorous confidence metrics" would be self-referential.
* **P3** is the most interesting mathematically and has a bonus tournament, but a profitable,
  robust agent needs an order-book simulator, opponent models and tuning that do not fit the time
  available, and its correctness is hard to demonstrate offline.
* **P4** depends on voice transcripts and policy definitions Yubi has not provided; most effort would
  go into data plumbing, not systems engineering.
* **P5** needs a market simulator for two years and 50 suitability profiles; easy to produce, hard to
  validate without invented assumptions.

## Risks identified up front (and what was done about them)

| Risk | Mitigation |
|---|---|
| Convention ambiguity (ACT/ACT and 30/360 have several variants) | Each variant named explicitly; bare names rejected; tests per variant against published values |
| Float rounding in money arithmetic | Decimal-34 reference engine; float64 only on the batch path behind a run-time parity gate |
| Stubs, ex-coupon, month-end and leap-year edge cases | Grid anchored on maturity; property-based tests over random dates; QuantLib cross-check |
| "Price elasticity of demand" has no data | Transparent iso-elastic model with calibration routine; documented as a model, not market fact |
| Performance claims without evidence | Subprocess-isolated benchmark harness; raw runs committed |

## Scope

In scope: fixed-rate bullet bonds (including zeros), frequencies 1/2/4/12, seven day counts, five
business-day conventions with holiday calendars, short/long front stubs, end-of-month rule,
ex-coupon periods, yield/clean/dirty quotes, YTM, Macaulay/modified duration, convexity, DV01,
demand elasticity, batch pricing with validation and rejection reporting.

Out of scope (documented in README "Known limitations"): floating-rate and inflation-linked bonds,
callable/putable/sinking-fund bonds, back stubs, curve-based (spread) pricing, US Treasury
simple-interest final period, money-market yield conventions.
