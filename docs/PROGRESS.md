# MediFlow progress

Live checklist for the build. Another session can resume from the first item that is not done.

## Milestones

- [x] 1. Scaffold — `pyproject.toml`, `Makefile`, `.gitignore`, `.env.example`, package layout
- [x] 2. Domain and config — models, enums, clock, exceptions, all constants in `config/`
- [x] 3. Data — deterministic demo scenario + seeded network, interface + in-memory repository
- [x] 4. Services — forecast, expiry, redistribution, procurement, explainer, summary, engine
- [x] 5. API — versioned routes, generic pagination, validation, security headers, rate limit, body limit, gzip
- [x] 6. Web UI — modular ES/CSS dashboard, heatmap, tables with Show more, approvals, spike control, drawer & SVG chart
- [x] 7. Tests — 72 unit, edge-case, demo-scenario, cold-chain, what-if, Ask Q&A, API contract, validation, and rate-limit tests (~98% coverage)
- [x] 8. Docs and CI — README (with KPI definitions, Project Structure, quality checks, assumptions, limitations), architecture, GitHub Actions + `scripts/check_function_length.py`
- [x] 9. Verification — ruff, eslint (`<= 30` lines/fn), mypy (`src`), function-length & Radon (`CC <= 10`), pytest --cov, live endpoint sweep
- [x] 10. Refactor Pass — Parameter dataclasses (`<= 4` params), `MappingProxyType`, `SnapshotCache`, JS JSDoc + `<= 30`-line JS helpers
- [x] 11. Ask MediFlow — Rate-limited `GET /api/v1/ask?q=...` natural-language Q&A over forecasts, expiry, procurement, and KPIs
- [x] 12. Problem Alignment, Cold Chain & Non-Mutating What-If — `docs/PROBLEM_ALIGNMENT.md`, 2–8°C transfer guardrails + badges, and overlay-based `simulate_spike` KPI deltas

## Decisions already locked

- Persona: regional health supply coordinator for hospitals, PHCs, and community pharmacies.
- Simulation date is frozen at 2026-12-06 so the demo does not drift.
- Forecasting is weighted moving average + damped linear trend + weekday factor + spike detection.
- Gemini is optional, called only for a single explanation, and never required.
- State is in memory and resets when the process stops.
- Every function in `src/` is enforced at `<= 30` lines via `scripts/check_function_length.py`.
- Dashboard KPI reports `stockouts_addressable` (covering replenishment lead time).

## Next

All milestones and post-audit fixes complete. Ready for submission.
