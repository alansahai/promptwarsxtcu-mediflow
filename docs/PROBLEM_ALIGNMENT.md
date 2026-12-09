# MediFlow — Problem Alignment Matrix

MediFlow addresses **The Last-Mile Healthcare Crisis: Preventing Essential Medicine Stockouts Before They Happen** for a Regional Health Supply Coordinator overseeing simulated hospitals, primary health centres (PHCs), and community pharmacies.

## 1. Core Feature Traceability

| Core Feature | Backend Modules | API Endpoints | UI Sections | Tests |
| :--- | :--- | :--- | :--- | :--- |
| **1. Predictive Stockout Intelligence** | `src/mediflow/services/forecast_math.py`, `src/mediflow/services/forecasting.py`, `src/mediflow/services/engine.py` | `GET /api/v1/forecast`, `GET /api/v1/dashboard/summary`, `POST /api/v1/simulate/consumption-spike` | **Network Supply Overview** KPI cards (`#kpi-heading`), **Risk Heatmap** (`#heatmap-heading`), **Forecast & Stockout Watchlist** (`#at-risk-heading`), **Simulate Demand Spike** (`#spike-heading`) | `tests/test_forecasting.py`, `tests/test_engine_and_seed.py`, `tests/test_api.py` |
| **2. Medicine Expiry Intelligence (FEFO)** | `src/mediflow/services/expiry.py`, `src/mediflow/services/engine.py` | `GET /api/v1/expiry-risk`, `GET /api/v1/inventory` | **Expiry Intelligence (FEFO)** (`#expiry-heading`), **Wastage Avoided** KPI card (`#kpi-wastage-units`) | `tests/test_expiry.py`, `tests/test_engine_and_seed.py`, `tests/test_api.py` |
| **3. Smart Resource Redistribution** | `src/mediflow/services/redistribution.py`, `src/mediflow/services/redistribution_scoring.py`, `src/mediflow/services/utils.py`, `src/mediflow/services/engine.py` | `GET /api/v1/transfers/proposals`, `POST /api/v1/transfers/{proposal_id}/approve`, `POST /api/v1/transfers/{proposal_id}/reject` | **Smart Redistribution Proposals** (`#proposals-heading`) with status filter, `Approve`/`Reject` actions, and **Stockouts Addressable** / **Open Proposals** KPI cards | `tests/test_redistribution.py`, `tests/test_engine_and_seed.py`, `tests/test_api.py` |
| **4. Intelligent Procurement Planning** | `src/mediflow/services/procurement.py`, `src/mediflow/services/utils.py`, `src/mediflow/services/engine.py` | `GET /api/v1/procurement/recommendations`, `GET /api/v1/dashboard/summary` | **Procurement Recommendations** (`#procurement-heading`) | `tests/test_procurement.py`, `tests/test_engine_and_seed.py`, `tests/test_api.py` |
| **5. AI Decision Intelligence & Q&A** | `src/mediflow/services/explain.py`, `src/mediflow/services/gemini_adapter.py`, `src/mediflow/services/ask_intent.py`, `src/mediflow/services/ask.py`, `src/mediflow/services/engine.py` | `GET /api/v1/insights/{facility_id}/{medicine_id}`, `GET /api/v1/ask` | **AI Decision Drawer** (`#insight-drawer` with rationale, metrics, block reason, 30-day SVG projection chart), **Ask MediFlow** (`#ask-heading`) | `tests/test_explain.py`, `tests/test_ask.py`, `tests/test_api.py` |

Supporting layers shared across all five pillars:
- **Domain & Config:** `src/mediflow/domain/` (`models.py`, `insights.py`, `enums.py`, `clock.py`, `exceptions.py`) and `src/mediflow/config/` (`constants.py`, `catalogue.py`, `params.py`).
- **Data & Seeding:** `src/mediflow/data/interface.py`, `src/mediflow/data/repository.py`, `src/mediflow/data/seed.py`, `src/mediflow/data/seed_network.py`.
- **API & Web Layer:** `src/mediflow/main.py`, `src/mediflow/api/deps.py`, `src/mediflow/api/schemas.py`, `src/mediflow/web/` (`index.html`, `base.css`, `components.css`, `api.js`, `drawer.js`, `render.js`, `app.js`).

---

## 2. Demo Scenario — Observed Numbers (`as_of = 2026-12-06`)

Running `SupplyEngine` over `build_seed(2026-12-06)` produces the following exact output:

- **Network KPIs (`GET /api/v1/dashboard/summary`):**
  - `items_at_risk`: **`17`** (`4` `CRITICAL`, `13` `HIGH`)
  - `stockouts_addressable`: **`16`** (`FAC-09` and `FAC-11` lack cold-chain capability for `MED-OXYT`; one stays unaddressed by transfers or procurement)
  - `wastage_avoided_units`: **`110`** (`wastage_avoided_value`: **`1157.0`**)
  - `open_proposals`: **`29`**
  - `facilities`: **`11`** (`FAC-A`, `FAC-B`, `FAC-C`, `FAC-04`..`FAC-11`), `medicines`: **`15`** (`MED-X`, `MED-Y`, `MED-Z` + 12 essential medicines), `data_version`: **`1`**
- **Imminent Stockout (`FAC-A`, `MED-X`):**
  - `usable_stock`: **`5` units** (`expired_stock = 0`)
  - `average_daily_demand`: **`1.214` units/day**
  - `days_to_stockout`: **`4.08` days** (`stockout_date = 2026-12-10`)
  - `risk`: **`CRITICAL`**, `confidence`: **`0.68`**
- **Surplus & Near-Expiry Risk (`FAC-B`, `MED-X`):**
  - Batch `B-FAC-B-MED-X-1`: `quantity = 40`, `days_to_expiry = 45` (`2027-01-20`), `projected_consumption = 26`, `at_risk_quantity = 14`, `action = TRANSFER`
  - Batch `B-FAC-B-MED-X-2`: `quantity = 60`, `days_to_expiry = 450`, `projected_consumption = 60`, `at_risk_quantity = 0`, `action = MONITOR`
- **Automated Redistribution Proposal (`FAC-B` → `FAC-A`, `MED-X`):**
  - Proposal `PROP-X-B-A-1-1`: `quantity = 12` units from batch `B-FAC-B-MED-X-1`, `distance_km = 33.36`, `arrival_date = 2026-12-06` (same day), `expiry_date = 2027-01-20`, `score = 81.53 / 100`, `status = PENDING_APPROVAL`.

---

## 3. Dashboard KPI Definitions

- **`items_at_risk`:** Count of `(facility_id, medicine_id)` pairs whose forecast risk is `CRITICAL` (`<= 5.0d`) or `HIGH` (`<= 10.0d`).
- **`stockouts_addressable`:** Count of at-risk `(facility_id, medicine_id)` pairs that have either:
  - `(usable_stock + in_time_proposed_inbound) / average_daily_demand >= lead_time_days`, or
  - an active `ProcurementRecommendation`.
  Always satisfies `stockouts_addressable <= items_at_risk`. Represents pending or approved coverage that has not yet been physically executed.
- **`wastage_avoided_units` / `wastage_avoided_value`:** Sum across `PENDING_APPROVAL` and `APPROVED` proposals of `min(proposal.quantity, batch_at_risk_quantity)` from FEFO `ExpiryAssessment`, capped per donor batch so stock the donor would consume locally is never counted.
- **`open_proposals`:** Count of transfer proposals currently in `PENDING_APPROVAL`.

---

## 4. Explicit Assumptions & Known Limitations

### Assumptions
- All facility coordinates, inventories, batches, and 90-day consumption histories are simulated around a frozen reference date (`2026-12-06`, `RANDOM_SEED = 20261206`).
- Demand spike simulation inputs are bounded to `1..14` days (`MAX_SPIKE_DAYS`) and `1..500` extra units/day (`MAX_SPIKE_UNITS_PER_DAY`).
- Deterministic story overrides inject specific operational edge cases onto the generated 11-facility network (`FAC-04` `MED-INSU` critical shortage, `FAC-05` `MED-OXYT` near-expiry lot, `FAC-06` `MED-ADRN` 3-day sparse history, `FAC-11` `MED-ARTA` zero demand).
- Watchlist, expiry, and procurement tables paginate initially (`40`, `15`, and `15` rows) with accessible **Show more** controls (`aria-live` row-count announcements).
- `GEMINI_API_KEY` is read from `.env` or OS environment variables; external Gemini calls execute only when set, send aggregate logistics figures only (never PII), and fall back silently on any network/API error.

### Known Limitations
- Persistence uses a thread-safe in-memory repository (`InMemoryRepository`); state resets on process restart (no external SQL database).
- Travel distance and transit times use Haversine great-circle distance (`45 km/h`, minimum `1.5h`) rather than live road-network routing.
- Redistribution enforces cold-chain capability (`cold_chain_required` / `cold_chain_capable`) at facility level assuming refrigerated transit between capable sites, and evaluates single-trip point-to-point lanes (`<= 3` trips per pair, `80` units/trip) without multi-stop milk-run consolidation.
- API routes do not enforce user authentication; the console targets an internal trusted demo evaluator session with strict input validation and rate limiting.
