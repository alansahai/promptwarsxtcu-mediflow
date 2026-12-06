# MediFlow Architecture

## Layered Design

MediFlow enforces strict separation of concerns with zero business logic inside API route handlers:

- **`config.py`**: Frozen parameter dataclasses (`ForecastParams`, `TransferLimits`, `ProcurementParams`, `ExpiryParams`, `AppSettings`) and all scenario constants. No numeric tuning literals live in services.
- **`domain/`**: Immutable Pydantic v2 models (`models.py`), injectable clock (`clock.py`), and safe domain exceptions (`exceptions.py`).
- **`data/`**: Deterministic network seeder (`seed.py`) and thread-safe in-memory store (`repository.py`) behind `AbstractRepository`.
- **`services/`**: Pure analytics modules:
  - `forecasting.py`: Weighted moving average + damped linear trend + weekday factor + spike detection.
  - `expiry.py`: FEFO day-by-day batch depletion and transfer/return classification.
  - `redistribution.py`: Priority-queue greedy matching under safety, shelf-life, distance, capacity, and deadline constraints.
  - `procurement.py`: Transfer-aware reorder point and order-up-to planning.
  - `explain.py`: Deterministic offline rule-based explainer + optional `GEMINI_API_KEY` natural-language rewrite.
  - `engine.py`: Coordinates all services and caches the computed `NetworkSnapshot` by `repo.version()`.
- **`api/` & `main.py`**: Versioned REST endpoints (`/api/v1/*`), strict Pydantic validation, security headers, CORS, body-size limit, gzip compression, sliding-window rate limiting, and static UI serving.
- **`web/`**: Self-contained HTML/CSS/vanilla JS console with custom inline SVG projection charts and full keyboard/screen-reader accessibility.

## Algorithmic & Caching Complexity

1. **Snapshot Caching (`SupplyEngine.snapshot`)**:
   - All forecasts, expiry assessments, transfer proposals, procurement recommendations, and KPIs are computed **once per repository data version** (`repo.version()`) and cached under a re-entrant lock.
   - Read requests (`GET /forecast`, `/expiry-risk`, `/transfers/proposals`, `/procurement/recommendations`, `/dashboard/summary`, `/insights/...`) run in `O(1)` lookup/filter time without recomputing analytics.
   - Mutations (`approve`, `reject`, `simulate/consumption-spike`) increment `repo.version()`, automatically invalidating the cache on the next read.
2. **Forecasting (`forecast_network`)**:
   - Pre-indexes batches in `O(B)` and consumption in `O(C)` before evaluating `F * M` pairs in `O(F * M * H)` where `H = 90` history days.
3. **Redistribution Matching (`propose_transfers`)**:
   - Sorts usable batches per medicine once by `(expiry_date, id)` in `O(B log B)`.
   - Orders at-risk receivers in a min-heap by `days_to_stockout` ascending in `O(R log R)`.
   - Pops the most urgent receiver and scans only remaining non-empty donor batches of the matching medicine, avoiding `O((F*M)^2)` all-pairs brute force.

## Security Boundaries

- Strict Pydantic schemas (`extra="forbid"`) and regex-validated path/query identifiers.
- Security headers (`Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`).
- Request body size limit (`65,536` bytes) and per-client sliding-window rate limiting (`20` mutations / `60s`) on state-changing endpoints.
- Safe DOM rendering in `web/app.js` using `textContent` and `document.createElement` only (`innerHTML` is never used).
- Optional Gemini API calls send only non-PII aggregate metrics and fail silently back to the deterministic explainer.
