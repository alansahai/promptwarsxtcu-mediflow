# MediFlow — AI Medicine Supply Intelligence Platform

> **Chosen Vertical & Persona:** **Regional Health Supply Coordinator** managing a regional network of **hospitals, primary health centres (PHCs), and community pharmacies**.

## Problem Summary

**The Last-Mile Healthcare Crisis: Preventing Essential Medicine Stockouts Before They Happen.**

Essential medicines frequently sit idle—and even expire—at one facility while a neighbouring clinic kilometres away stocks out, because coordinators lack unified visibility, forward demand forecasts, and actionable redistribution plans. **MediFlow** runs on simulated regional network data to:

1. **Predict** stockouts before they occur.
2. **Detect** near-expiry stock using FEFO simulation.
3. **Recommend** feasible, scored inter-facility transfers for authorised approval.
4. **Plan** procurement without double-counting incoming transfers or orders.
5. **Explain** every risk and recommendation transparently offline (with optional Gemini polishing).

---

## Architecture

```mermaid
flowchart LR
    UI["Web Console (HTML/CSS/JS + SVG)"] --> API["FastAPI /api/v1 + Security Middleware"]
    API --> ENG["SupplyEngine (Version-Keyed Cache)"]
    ENG --> FC["Forecasting Service"]
    ENG --> EXP["Expiry Service (FEFO)"]
    ENG --> RED["Redistribution Service (Heap Matcher)"]
    ENG --> PROC["Procurement Service"]
    ENG --> AI["Decision Explainer (Deterministic + Optional Gemini)"]
    ENG --> REPO["AbstractRepository / InMemoryRepository"]
    SEED["Deterministic Seeder (Demo + 8x12 Network)"] --> REPO
```

See [docs/PROBLEM_ALIGNMENT.md](docs/PROBLEM_ALIGNMENT.md) for the feature-to-code/test traceability matrix and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for full layered details and Big-O complexity notes.

---

## Approach & Core Logic

### 1. Predictive Stockout Intelligence (`services/forecasting.py`)
- **Method:** Explainable hybrid time-series model combining:
  - **14-day Linearly Weighted Moving Average (WMA)** giving higher weight to recent days.
  - **28-day Damped Linear Trend** (`0.5 * OLS slope`) so trends do not extrapolate explosively.
  - **56-day Day-of-Week Factor** clamped to `[0.75, 1.35]`.
  - **Spike Detection**: triggers when the last 3-day mean exceeds `2.0x` the prior 28-day median (or `>= 5.0` units/day when baseline median is zero), elevating near-term demand with `0.8x` daily decay.
- **Confidence Score (`[0.20, 0.95]`)**: derived from trailing 1-step WMA forecast error, scaled down when history is below `14` days, and penalized by `0.75x` during active spikes.
- **Risk Thresholds:**
  - `CRITICAL`: `<= 5.0` days to stockout
  - `HIGH`: `<= 10.0` days to stockout
  - `MEDIUM`: `<= 21.0` days to stockout
  - `LOW`: `> 21.0` days (or zero demand)
- Already-expired batches (`expiry_date < as_of`) are excluded from `usable_stock` and reported separately in `expired_stock`.

### 2. Medicine Expiry Intelligence (`services/expiry.py`)
- Simulates day-by-day **FEFO (First-Expired, First-Out)** consumption for every usable batch.
- Flags unconsumed units (`at_risk_quantity`) and assigns an action:
  - `TRANSFER` when a facility within `150 km` has higher demand (`>= 1.25x` local or `CRITICAL`/`HIGH` risk) and shelf life covers transit.
  - `DISCOUNT_OR_RETURN` for expired lots or at-risk lots with no nearby transfer receiver.
  - `FEFO` (`USE_FIRST`) when fully consumable and expiring within `60` days.
  - `MONITOR` otherwise.

### 3. Smart Redistribution (`services/redistribution.py`)
- **Priority-Queue Matching (`O(R log R + B log B)`):** Receivers (`<= 21d` cover) are popped from a min-heap ordered by shortest days to stockout; donor batches are sorted by earliest expiry.
- **Hard Constraints:**
  - Donor keeps `lead_time_days * avg_demand + 1.65 * std * sqrt(lead_time_days)`.
  - Great-circle distance `<= 150 km`; transit time `max(1.5h, distance / 45 km/h)`.
  - Transfer must arrive **strictly before** the receiver's `stockout_date`.
  - Remaining shelf life at arrival must exceed destination days needed to consume the transferred units.
  - Vehicle capacity cap `80` units/trip (max `3` trips per receiver-medicine pair); no double allocation of donor batches; rejected pairs are suppressed.
  - **Cold-chain `2–8°C` compatibility:** Medicines with `cold_chain_required=True` (such as Insulin `MED-INSU` and Oxytocin `MED-OXYT`) may only transfer when **both** donor and receiver facilities have `cold_chain_capable=True`; blocked requests surface an explicit cold-chain explanation and UI `COLD 2-8C` badge.
- **Score Formula (`0–100`):**
  $$\text{Score} = 100 \times (0.40 \cdot U + 0.25 \cdot E + 0.20 \cdot P + 0.15 \cdot F)$$
  where $U$ = receiver urgency, $E$ = donor batch proximity to expiry, $P$ = route proximity, and $F$ = fraction of need filled.

### 4. Intelligent Procurement Planning (`services/procurement.py`)
- $\text{Safety Stock} = z \cdot \sigma \cdot \sqrt{\text{Lead Time}}$ ($z = 1.65$)
- $\text{Reorder Point} = (\bar{D} \times \text{Lead Time}) + \text{Safety Stock}$
- $\text{Net Position} = \text{Usable Stock} + \text{Pending Inbound Transfers} + \text{In-Transit Orders} - \text{Outbound Transfers}$
- Recommends `Order Qty = ceil(Order-Up-To - Net Position)` when `Net Position <= Reorder Point`, avoiding double counting across transfers and purchase orders.

### 5. AI Decision Intelligence (`services/explain.py`)
- **Offline-First:** Deterministic rule-based explainer produces plain-language rationales, quantitative drivers, affected peer facilities, transfer block reasons, and a 30-day projection curve.
- **Optional Gemini Enhancement:** When `GEMINI_API_KEY` is configured in `.env`, rewrites the narrative naturally via Gemini REST API (`2.5s` timeout) using only non-PII aggregate numbers. Any failure or timeout silently falls back to the deterministic text.

### Dashboard KPI Definitions
- **Items at Risk (`items_at_risk`):** Count of `(facility, medicine)` pairs whose forecast risk is `CRITICAL` or `HIGH`.
- **Stockouts Addressable (`stockouts_addressable`):** *At-risk items with a pending or approved action that covers demand through the replenishment lead time. Not yet executed.* Counted only when `(usable_stock + in_time_proposed_inbound) / average_daily_demand >= lead_time_days` OR a procurement recommendation exists for that pair. Always satisfies `stockouts_addressable <= items_at_risk`.
- **Wastage Avoided (`wastage_avoided_units` / `wastage_avoided_value`):** Sum across `PENDING_APPROVAL` and `APPROVED` proposals of `min(proposal.quantity, batch_at_risk_quantity)` from FEFO `ExpiryAssessment`, capped per donor batch so locally consumable stock is never counted.
- **Open Proposals (`open_proposals`):** Count of proposals currently in `PENDING_APPROVAL`.

---

## Demo Scenario Walkthrough

1. **Seeded Balances (Simulation Date `2026-12-06`):**
   - **Medicine X:** `FAC-A = 5`, `FAC-B = 100` (`40` expiring in `45d`, `60` in `450d`), `FAC-C = 20`.
   - **Medicine Y:** `FAC-A = 80` usable (`+5` expired excluded), `FAC-B = 10`, `FAC-C = 15`.
   - **Medicine Z:** `FAC-A = 20`, `FAC-B = 15`, `FAC-C = 120` (`50` expiring in `30d`).
   - Plus **8 generated facilities** (`FAC-04`..`FAC-11`) and **12 essential medicines** (Paracetamol, Amoxicillin, ORS, Insulin, Metformin, Amlodipine, Salbutamol, Oxytocin, Zinc, Artemether-lumefantrine, Ciprofloxacin, Adrenaline) with **90 days** of seeded history (`RANDOM_SEED = 20261206`).
2. **Immediate Alert:** `FAC-A` consumes `1.25/day` of Medicine X and hits stockout in **`4.0 days` (`CRITICAL`)**.
3. **Automated Match:** MediFlow flags `FAC-B`'s near-expiry lot (`LOT-X-B-1`, 40 units expiring in 45d) as at-risk for expiry and proposes transferring units from `FAC-B` to `FAC-A` (`33.4 km`, same-day arrival) with `PENDING_APPROVAL`.
4. **What-If Simulation:** Use **Simulate Demand Spike** in the UI (or `POST /api/v1/simulate/consumption-spike`) to preview simulated forecasts, proposals, and KPI deltas over an isolated overlay (**Simulation only, live data unchanged**).

---

## Setup & Run (3 Commands)

```bash
python -m pip install -e ".[dev]"
python -m uvicorn --app-dir src mediflow.main:app --host 127.0.0.1 --port 8000
# Open http://127.0.0.1:8000 (API docs at http://127.0.0.1:8000/docs)
```

Optional `.env` configuration (copy `.env.example` to `.env`):
- `GEMINI_API_KEY`: optional Gemini key for natural-language explanation rewrites (disabled by default).

---

## API Overview (`/api/v1`)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/v1/health` | Service status, simulation date, and data version |
| `GET` | `/api/v1/facilities` | Paginated regional facilities |
| `GET` | `/api/v1/medicines` | Paginated medicine catalogue |
| `GET` | `/api/v1/inventory` | Batch inventory (filters: `facility_id`, `medicine_id`) |
| `GET` | `/api/v1/forecast` | Forecasts (filters: `facility`, `medicine`, `risk`) |
| `GET` | `/api/v1/expiry-risk` | FEFO batch expiry assessments |
| `GET` | `/api/v1/transfers/proposals` | Redistribution proposals (filter: `status`) |
| `POST` | `/api/v1/transfers/{id}/approve` | Approve proposal (deducts batch, adds inbound transit, logs audit) |
| `POST` | `/api/v1/transfers/{id}/reject` | Reject proposal (logs audit, suppresses pair key) |
| `GET` | `/api/v1/procurement/recommendations` | Transfer-aware purchase orders |
| `GET` | `/api/v1/insights/{facility_id}/{medicine_id}` | AI decision rationale & 30-day projection |
| `GET` | `/api/v1/ask?q=...` | Natural-language Q&A over supply state (max 200 chars, rate-limited) |
| `GET` | `/api/v1/dashboard/summary` | Network KPIs |
| `POST` | `/api/v1/simulate/consumption-spike` | Non-mutating what-if surge returning forecast, proposals & KPI deltas |

---

## Testing & Quality Checks

```bash
make lint       # ruff check . && ruff format --check .
make lint-js    # npx --yes eslint src/mediflow/web/*.js
make typecheck  # mypy src (strict mode)
make quality    # python scripts/check_function_length.py (0 functions > 30 lines)
make test       # pytest --cov (72 tests, ~98% coverage)
```

---

## Security, Efficiency & Accessibility

- **Security:** Strict Pydantic `extra="forbid"` schemas, regex-validated IDs/reviewer names, CSP (`script-src 'self'`, `style-src 'self'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, restrictive CORS, 64 KB body limit, sliding-window mutation rate limiting (`20/60s`), zero `innerHTML` usage, and non-leaking error envelopes.
- **Efficiency:** Version-keyed `NetworkSnapshot` caching avoids per-row recomputation; min-heap urgency matching + pre-sorted donor batches avoid `O(n^2)` cross-network brute force; paginated endpoints and GZip compression.
- **Accessibility:** Semantic landmarks, skip-to-content link, keyboard-trapped modal drawer (`Esc` to close, focus return), ARIA live announcements, icons + text on every risk badge (never colour-only), `<caption>`/`scope` on all tables, SVG chart `role="img"` + text summary, responsive down to `360px`, and `prefers-reduced-motion` / `prefers-color-scheme` support.

---

## Project Structure

Each Python and frontend module owns a single responsibility:

- `src/mediflow/main.py` — FastAPI application factory, security/CORS/GZip middleware, body limit, and top-level error handler.
- `src/mediflow/api/deps.py` — Sliding-window rate limiter, pagination/filter dependencies, and engine injection.
- `src/mediflow/api/routes.py` — Versioned `/api/v1` REST endpoints for dashboard data, transfers, simulation, and insights.
- `src/mediflow/api/schemas.py` — Strict Pydantic (`extra="forbid"`) request, query, error, and pagination schemas.
- `src/mediflow/config/constants.py` — Simulation date, forecasting horizons, risk thresholds, and validation regex bounds.
- `src/mediflow/config/catalogue.py` — Regional facility coordinates, essential medicine master catalogue, and demo demand rates.
- `src/mediflow/config/params.py` — Frozen parameter dataclasses, `EngineParams`, `.env` loader, `AppSettings`, and logging configuration.
- `src/mediflow/domain/enums.py` — Core domain enumerations (`FacilityType`, `RiskLevel`, `ExpiryAction`, `TransferStatus`, `Urgency`).
- `src/mediflow/domain/clock.py` — Deterministic simulation clock abstraction (`Clock`, `FixedClock`).
- `src/mediflow/domain/exceptions.py` — Domain error hierarchy (`MediFlowError`, `NotFoundError`, `ValidationError`, `ConflictError`, `RateLimitError`).
- `src/mediflow/domain/models.py` — Core domain entities (`Facility`, `Medicine`, `StockBatch`, `ItemForecast`, `TransferProposal`, `DashboardSummary`).
- `src/mediflow/domain/insights.py` — Decision explanation payload models (`ProjectionPoint`, `Insight`).
- `src/mediflow/data/interface.py` — Thread-safe repository interface (`AbstractRepository`).
- `src/mediflow/data/repository.py` — Version-tracked in-memory repository (`InMemoryRepository`) with `RLock`.
- `src/mediflow/data/seed.py` — Reproducible seeding entry point uniting the demo story and regional network.
- `src/mediflow/data/seed_network.py` — Deterministic 90-day regional network history and batch generator.
- `src/mediflow/services/utils.py` — Shared Haversine distance, transit-time, cold-chain check, and active-inbound helpers.
- `src/mediflow/services/forecast_math.py` — Hybrid WMA, damped OLS trend, weekday factor, and spike projection math.
- `src/mediflow/services/forecasting.py` — Per-pair and network demand forecasting and stockout classification.
- `src/mediflow/services/expiry.py` — Day-by-day FEFO batch consumption simulation and wastage risk assessment.
- `src/mediflow/services/redistribution_scoring.py` — Transfer quantity bounds, timeline feasibility checks, and 0-100 scoring.
- `src/mediflow/services/redistribution.py` — Priority-queue receiver-to-batch transfer matching (`O(R log R + B log B)`).
- `src/mediflow/services/procurement.py` — Safety-stock, reorder-point, and transfer-aware purchase order calculator.
- `src/mediflow/services/gemini_adapter.py` — Optional non-PII Gemini REST rewrite client with silent fallback.
- `src/mediflow/services/ask_intent.py` — Query normalisation, lookup tables, intent classification, and entity matching.
- `src/mediflow/services/ask.py` — Intent-specific Ask MediFlow response builder over analytics services and Gemini rewrite.
- `src/mediflow/services/explain.py` — Deterministic decision rationale builder, block-reason diagnosis, and 30-day projection.
- `src/mediflow/services/summary.py` — Dashboard KPI aggregator (`items_at_risk`, `stockouts_addressable`, `wastage_avoided`).
- `src/mediflow/services/engine.py` — `SnapshotCache` and `SupplyEngine` orchestrating analytics, approvals, and simulations.
- `src/mediflow/web/api.js` — Shared state, DOM helpers, accessibility announcements, and `fetchJson` client.
- `src/mediflow/web/drawer.js` — Insight drawer population, accessible SVG projection chart, and keyboard focus trap.
- `src/mediflow/web/render.js` — Header KPIs, heatmap matrix, proposals table, and paginated data tables.
- `src/mediflow/web/app.js` — Dashboard bootstrap, filter controls, Show-More pagination, and spike simulation handler.

---

## Contributing & Quality Checks

Before committing changes, run all automated checks (`make check`):

```bash
make lint       # ruff check . && ruff format --check .
make lint-js    # npx --yes eslint src/mediflow/web/*.js (const/let, ===, <= 30 lines/fn)
make typecheck  # mypy src (strict mode)
make quality    # python scripts/check_function_length.py (0 functions > 30 lines)
make test       # pytest --cov (55+ tests, ~98% coverage)
```

Code standards enforced across reviews:
- Keep Python functions `<= 30` lines, cyclomatic complexity at Radon grade A or B (`CC <= 10`), and `<= 4` parameters (use frozen request/config dataclasses).
- Keep JavaScript modules ES2022 with `const`/`let` only, `===` comparisons, JSDoc comments on all exports, and `<= 30` lines per function.

---

## Assumptions & Limitations

### Explicit Assumptions
- All stock, facilities, coordinates, and consumption history are simulated around a frozen date (`2026-12-06`) so demo metrics remain reproducible.
- Spike simulation is capped at `14` days (`MAX_SPIKE_DAYS`) and `500` extra units/day (`MAX_SPIKE_UNITS_PER_DAY`).
- Deterministic story overrides are injected onto the generated network so edge cases appear immediately on startup: `FAC-04` (`MED-INSU` critical shortage), `FAC-05` (`MED-OXYT` near-expiry lot), `FAC-06` (`MED-ADRN` 3-day sparse history), and `FAC-11` (`MED-ARTA` zero demand).
- UI tables initially display `40` forecast rows and `15` expiry/procurement rows, with accessible **Show more** buttons (`aria-live` count updates) to expand all remaining rows.
- `GEMINI_API_KEY` is read from the OS environment even when `.env` is absent; remote Gemini calls occur only when it is set, and **no PII is ever stored or sent**.

### Known Limitations
- State is held in an in-memory thread-safe repository and resets on process restart (no external database).
- Transit times use great-circle Haversine distance (`45 km/h`, minimum `1.5h`) rather than live road routing.
- Cold-chain capability is modelled at facility level (assuming refrigerated vehicles are dispatched when both sites are cold-chain capable).
- Single-trip point-to-point routing only (no multi-stop milk-run consolidation).

## Future Work

- Persistent PostgreSQL repository implementation behind `AbstractRepository`.
- Road-network travel time integration and cold-chain temperature constraints.
- Multi-echelon central medical store replenishment and role-based SSO authentication.
