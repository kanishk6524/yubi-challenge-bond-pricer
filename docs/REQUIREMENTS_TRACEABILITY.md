# Requirement traceability matrix

Source: *Yubi Engineering Campus Challenge: Guidelines & Protocol* (PDF, 4 pages). Status reflects
evidence in this repository at the frozen commit. "Candidate" = requires the candidate's own action.

| # | Requirement (PDF wording, abridged) | Page | Implementation | Verification | Status |
|---|---|---|---|---|---|
| R1 | Select one of the five problems | 1 | Problem 1, High-Precision Bond Pricing Engine | `docs/PROBLEM_SELECTION.md` | Done |
| R2 | Deterministic engine | 1 | Pure functions, immutable inputs, sorted output, no RNG in the pipeline | `test_output_is_byte_identical_across_runs`, `test_batch_result_is_independent_of_input_order`, INV10 | Done |
| R3 | High-throughput | 1 | Vectorised float64 kernels, profiled planner, multi-process planning | `benchmarks/results/benchmark_docker.md`, `docs/PERFORMANCE.md` | Done |
| R4 | Handles market data | 1 | `marketdata.py`: quotes (yield/clean/dirty), timestamps, staleness, conflicts, holidays | `test_validation.py::test_bad_quotes` and siblings | Done |
| R5 | Complex term-sheet conventions | 1 | Frequencies 1/2/4/12, EOM rule, short/long front stubs, 5 business-day conventions, holidays, ex-coupon, redemption | `test_schedule.py` | Done (front stubs only: see limitations) |
| R6 | Day-count fractions | 1 | ACT/360, ACT/365F, ACT/ACT ISDA, ACT/ACT ICMA, 30/360 US, 30/360 Bond, 30E/360; ambiguous names rejected | `test_daycount.py`, QuantLib day-count comparison | Done |
| R7 | Cash-flow schedules | 1 | `schedule.build_plan`, `cashflows.csv` output | INV5, `test_schedule.py`, QuantLib cross-check | Done |
| R8 | Price elasticity of demand | 1 | `elasticity.py`: iso-elastic model, arc elasticity, OLS calibration, demand response per bp; yield elasticity of price | `test_elasticity.py` | Done (model, not market data: documented) |
| R9 | Any tech stack; AI assistants permitted | 1 | Python 3.12, NumPy; Claude Code | `docs/AI_AUDIT_LOG.md` | Done |
| R10 | Hard cutoff Sunday 5:00 PM IST; commits after are disqualified | 1 | Frozen commit recorded in SUBMISSION.md | `git log` timestamp | Candidate: confirm date with coordinator, push before cutoff |
| R11 | Submit repo link to campus coordinator with name & roll number, problem id & title, URL, frozen SHA | 1 | SUBMISSION.md header | n/a | Candidate: name/roll/URL placeholders, send to coordinator |
| R12 | Public or reviewer-accessible GitHub repository | 1 | Repository prepared (git initialised, clean history, .gitignore) | n/a | Candidate: confirm repo name/visibility, then push |
| R13 | README.md with architecture, execution flow, run commands | 2 | `README.md` | Read-through | Done |
| R14 | SUBMISSION.md following the template | 2-3 | `SUBMISSION.md`, 8 sections + header | Word count script in README "Verification" | Done (placeholders for candidate details) |
| R15 | Dockerfile or pinned lockfile | 2 | Both: digest-pinned multi-stage `Dockerfile`, hash-pinned `requirements*.lock`, `pyproject.toml` | `make run`, `make test` | Done |
| R16 | `src/` modular, enterprise-grade | 2 | 14 modules, acyclic dependencies | `docs/ARCHITECTURE.md` | Done |
| R17 | `tests/` unit, edge-case, invariant | 2 | 200 tests across 10 files | `make test` | Done |
| R18 | One-command execution, end to end on sample data within 3 minutes | 2 | `make run` (or the `docker run` line in README) | Timed in README from a cold build cache | Done |
| R19 | Strict dependency pinning, reproducible build | 2 | Base image by digest; `pip --require-hashes --no-deps` | Docker build log | Done |
| R20 | Automated invariant verification ("exact numerical parity", "compliance boundary enforcement") | 2 | 17 invariants; two-engine parity in tests and at run time; boundary enforcement on all inputs | `docs/INVARIANTS.md` | Done |
| R21 | No hardcoded logic, lookup tables or over-fitting; out-of-sample, stress, adversarial inputs | 2 | Everything computed from term sheets; no stored answers; Hypothesis random bonds; 20k-bond stress; adversarial sample rows | `test_invariants.py`, `test_concurrency_and_stress.py`, `sample_data/README.md` | Done |
| R22 | Codebase freeze after 5:00 PM IST | 2 | n/a | n/a | Candidate |
| R23 | SUBMISSION.md ≤ 800 words | 3 | Counted with `wc -w` | README "Verification" | Done |
| R24 | §1 Problem definition | 3 | SUBMISSION §1 | | Done |
| R25 | §2 Solution approach with use case, decision trade-offs | 3 | SUBMISSION §2 | | Done |
| R26 | §3 User interface design wherever applicable | 3 | CLI + machine-readable outputs; rationale for no GUI | | Done |
| R27 | §4 Mathematical formulation; data structures, algorithms, runtime primitives | 3 | SUBMISSION §4, `docs/TECHNICAL_DEFENSE.md` §3 | | Done |
| R28 | §5 Invariants, concurrency, edge conditions, adversarial scenarios | 3 | SUBMISSION §5, `docs/INVARIANTS.md` | | Done |
| R29 | §6 Benchmarks with environment parameters and baseline assumptions | 3 | SUBMISSION §6, `docs/PERFORMANCE.md`, raw JSON | | Done (measured only) |
| R30 | §7 Trade-offs, bottlenecks at 10x, remediation | 3 | SUBMISSION §7, `docs/PERFORMANCE.md` §6 | | Done |
| R31 | §8 AI audit log: tools used, at least one flawed-logic instance with diagnosis and fix | 3 | `docs/AI_AUDIT_LOG.md` (4 real entries), SUBMISSION §8 | | Done; candidate to add any other AI tools used |
| R32 | Correctness & invariants (35%) | 4 | See R20, R21, `docs/VALIDATION.md` | | Evidence provided |
| R33 | Engineering rigor & maintainability (25%) | 4 | Modular package, typed, docs, reproducible container | | Evidence provided |
| R34 | Performance & quantitative depth (20%) | 4 | Benchmarks, profiling, parity tolerances derived | | Evidence provided |
| R35 | Technical defense (20%) | 4 | `docs/TECHNICAL_DEFENSE.md` (33 Q&A, 6 exercises) | | Candidate to rehearse |
