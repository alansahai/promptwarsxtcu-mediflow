# MediFlow progress

Live checklist for the build. Another session can resume from the first item that is not done.

## Milestones

- [x] 1. Scaffold — `pyproject.toml`, `Makefile`, `.gitignore`, `.env.example`, package layout
- [x] 2. Domain and config — models, enums, clock, exceptions, all thresholds in `config.py`
- [x] 3. Data — complete `seed.py` (demo scenario + seeded network) and proposal state in `repository.py`
- [x] 4. Services — forecast, expiry, redistribution, procurement, explainer, engine
- [x] 5. API — versioned routes, validation, security headers, rate limit, body limit, gzip, cache
- [ ] 6. Web UI — dashboard, heatmap, tables, approvals, spike control, explanation drawer & chart
- [ ] 7. Tests — service units, demo scenario, API contract, validation, rate limit (90%+ coverage)
- [ ] 8. Docs and CI — README, architecture, GitHub Actions
- [ ] 9. Verification — ruff, mypy, pytest --cov, live endpoint sweep, UI demo check

## Decisions already locked

- Persona: regional health supply coordinator for hospitals, PHCs, and community pharmacies.
- Simulation date is frozen at 2026-12-06 so the demo does not drift.
- Forecasting is weighted moving average + damped linear trend + weekday factor + spike detection.
- Gemini is optional, called only for a single explanation, and never required.
- State is in memory and resets when the process stops.

## Next

Implement Milestone 6 (`web/`): responsive, accessible offline UI with KPIs, risk heatmap, tables, transfer approval flow, spike simulation, and explanation drawer with stock-projection chart.
