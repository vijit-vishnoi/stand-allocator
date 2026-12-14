# Airport Stand Allocator

A modular Python 3.10+ backend service for airport parking stand allocation, strict input validation auditing, and operational KPI reporting.

---

## 1. What Was Built

The system separates configuration, schemas, deterministic data generation, validation, allocation, metrics, and HTTP serving into small, single-responsibility modules:

- **`config.py`** — Centralizes file paths, the 6-hour planning window (`2027-01-15T06:00:00Z` to `12:00:00Z`), turnaround buffer (`BUFFER_MINUTES = 15`), aircraft size hierarchy (`S < M < L`), stand priorities (`PLB > REMOTE`), and the `AllocationConfig` settings object.
- **`models.py`** — Pydantic v2 enums, domain models (`Stand`, `Flight`, `DataIssue`, `FlightAllocation`), and API response schemas.
- **`generate_data.py`** — Deterministic seeded generator (`DEFAULT_SEED = 42`) producing `data/stands.csv` and `data/flights.csv` with a realistic morning peak and intentionally injected data defects.
- **`loader.py`** — Row-by-row CSV parser and validator for both CSVs. Never silently drops or alters rows: records every rejected or normalized row as a `DataIssue` with `raw_row`, `action` (`dropped` / `fixed`), and a planner-readable `reason`.
- **`allocator.py`** — Greedy stand allocation engine enforcing hard safety constraints (single occupancy, size compatibility, turnaround buffer) and soft preferences (`PLB > REMOTE`, smallest fitting `max_size`, tightest packing), plus specific unassigned conflict explanations.
- **`metrics.py`** — Computes assignment rate, PLB share, stand occupancy (per stand and overall), data rejection rate, sweep-line peak concurrent demand, and turnaround gap statistics.
- **`api.py`** — FastAPI app (`create_app` + lifespan initialization) holding validated schedules, allocations, metrics, and data issues in memory across 4 HTTP endpoints, plus serving the optional operational dashboard at `GET /` (`include_in_schema=False`).
- **`static/index.html`** — Optional zero-build operational dashboard (plain HTML, CSS, and vanilla JS) fetching live API endpoints to render a KPI summary strip, interactive `06:00Z`–`12:00Z` stand Gantt timeline, per-stand schedule inspector, unassigned flights table, and data validation issues table.
- **`tests/`** — `pytest` suite (`23` tests) verifying invariants, exact buffer boundaries, loader edge cases, metrics formulas, determinism, dashboard HTML serving, and HTTP endpoints.

---

## 2. How to Run

### Prerequisites
- Python **3.10+** (verified on Python `3.12.4`)

### Install Dependencies
```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux:        source .venv/bin/activate
pip install -r requirements.txt
```

### Generate Seeded CSV Data (Optional — Committed in `data/`)
```bash
python generate_data.py
# Optional custom seed:
python generate_data.py --seed 42
```

### Start the HTTP API
```bash
uvicorn api:app --reload
```
Once running, open the optional operational dashboard in a browser at **`http://127.0.0.1:8000/`** (or view interactive OpenAPI docs at `http://127.0.0.1:8000/docs`), or query the JSON API directly:
```bash
curl http://127.0.0.1:8000/allocations
curl "http://127.0.0.1:8000/allocations?status=unassigned"
curl http://127.0.0.1:8000/stands/P4
curl http://127.0.0.1:8000/metrics
curl http://127.0.0.1:8000/data-issues
```

> **Note on `GET /allocations?status=`:** Filtering by `status=assigned` or `status=unassigned` filters the returned `allocations` array while keeping `total_flights`, `assigned_count`, and `unassigned_count` representative of the full valid schedule.

### Run Tests
```bash
python -m pytest -v
```

---

## 3. Inputs & Rationale

### `data/stands.csv` (`stand_id,stand_type,max_size`)
Defines **9 stands** across both `PLB` and `REMOTE` and sizes `S`, `M`, `L`:

| Stand ID | Type | Max Size | Role in Scenario |
|---|---|---|---|
| `P1` | `PLB` | `S` | Scarce contact stand for small aircraft |
| `P2`, `P3` | `PLB` | `M` | Contact stands for small/medium narrowbodies |
| `P4` | `PLB` | `L` | Only widebody-capable contact stand |
| `R1`, `R2` | `REMOTE` | `S` | Overflow bussing stands for small aircraft |
| `R3`, `R4` | `REMOTE` | `M` | Overflow bussing stands for small/medium aircraft |
| `R5` | `REMOTE` | `L` | Only widebody-capable remote stand |

**Why this mix?** Only **4 of 9 stands (44%)** are `PLB`, and only **2 of 9** accept `L` aircraft (`P4`, `R5`). That makes `PLB` stands genuinely scarce and prevents widebody peaks from fitting trivially.

### `data/flights.csv` (`flight_id,aircraft_size,arrival_time,departure_time`)
Contains **44 rows** within the **`2027-01-15T06:00:00Z` to `2027-01-15T12:00:00Z`** planning window:
- **Early shoulder (`06:00Z`–`07:25Z`):** 8 flights with light contention.
- **Morning peak (`07:30Z`–`09:25Z`):** 18 flights creating `PLB` spillover onto `REMOTE`, overlapping `L` arrivals exceeding the 2 `L` stands, and peak concurrency (`12` aircraft) exceeding total stand capacity (`9`).
- **Late shoulder (`09:35Z`–`11:25Z`):** 10 valid flights (including 1 explicit `+02:00` offset flight) tapering off by `12:00Z`.
- **Size-appropriate ground times:** `S` (`30–45` min), `M` (`45–70` min), `L` (`75–105` min).
- **8 droppable bad rows** interleaved across the file to test data hygiene.

---

## 4. Data Issues & Handling

`loader.py` validates every row in both CSVs and logs all defects or normalizations to `GET /data-issues` (extra malformed CSV columns are sanitized under `"_extra_columns"` so issue serialization never fails). On the committed dataset (`44` flight rows, `9` stand rows):

| CSV Row | Flight ID | Issue Type | Action | Reason / Rationale |
|---|---|---|---|---|
| 4 | `FL906` | Outside window (before `06:00Z`) | `dropped` | `05:25Z–06:10Z` starts prior to planning window; partial-window flights are excluded to keep window metrics exact. |
| 8 | `FL901` | Departure before arrival | `dropped` | `08:40Z` arrival, `08:05Z` departure; cannot safely guess which timestamp is corrupt. |
| 14 | `FL902` | Zero-minute ground time | `dropped` | `07:50Z–07:50Z` violates minimum 1-minute ground time (`departure_time equals arrival_time`). |
| 20 | `FL903` | Invalid aircraft size (`XL`) | `dropped` | Size `XL` is not in `{S, M, L}`; cannot infer stand compatibility safely. |
| 26 | `FL904` | Missing timestamp | `dropped` | Empty `departure_time`; departure cannot be inferred. |
| 31 | `FL905` | Malformed / naive timestamp | `dropped` | `"2027-01-15 09:15"` lacks `T` and explicit timezone; guessing local vs. UTC is unsafe in flight ops. |
| 35 | `FL005` | Duplicate `flight_id` | `dropped` | First valid `FL005` (row 7) is kept; duplicate occurrence is dropped. |
| 37 | `FL036` | Explicit non-Z offset (`+02:00`) | `fixed` | `12:45+02:00–13:25+02:00` unambiguously maps to `10:45Z–11:25Z` and is safely normalized to UTC. |
| 44 | `FL907` | Outside window (past `12:00Z`) | `dropped` | `11:25Z–12:20Z` extends past `12:00Z` planning horizon. |

*(Additional structural checks in `loader.py` catch missing required CSV headers, extra/missing row columns, and invalid/duplicate rows in `stands.csv`.)*

---

## 5. How Allocation Works & Where Greedy Fails

### Flight Ordering
Valid flights are sorted deterministically by:
1. `arrival_time` ascending
2. `aircraft_size` descending (`L` > `M` > `S`) as primary tie-breaker
3. `departure_time` ascending, then `flight_id` ascending

### Hard Constraints (Never Violated)
1. **Single occupancy:** At most 1 aircraft per stand at any instant.
2. **Size compatibility:** `aircraft_size.rank <= stand.max_size.rank` (`S` fits `S/M/L`; `M` fits `M/L`; `L` fits `L` only).
3. **Turnaround buffer:** At least `BUFFER_MINUTES` (`15` min) between `prev.departure_time` and `next.arrival_time` on the same stand, checked symmetrically against all flights already assigned to that stand.

### Soft Preferences
Among stands satisfying all hard constraints, the allocator minimizes:
1. `stand_type.priority` (`PLB` = `0` before `REMOTE` = `1`)
2. `stand.max_size.rank` (smallest fitting `max_size` first to preserve larger stands)
3. Tightest packing (already-used stands with smallest adjacent turnaround gap before empty stands)
4. `stand_id` ascending (deterministic tie-break)

If no stand is eligible, the flight is marked `unassigned` with a specific reason distinguishing: (a) no stand supports the aircraft size, (b) all size-compatible stands fail specifically due to the `15`-minute turnaround buffer, or (c) all size-compatible stands directly overlap the flight's ground interval.

### Concrete Case Where This Greedy Algorithm Handles Badly
**Size-Upgrade Blocking (`PLB-L` Starvation):**  
Because `PLB > REMOTE` outranks `smallest fitting max_size`, consider two stands: `P4` (`PLB, L`) and `R3` (`REMOTE, M`), when `P2`/`P3` (`PLB, M`) are busy:
1. Flight `F_M` (size `M`, `07:00Z–08:00Z`) arrives first. Both `P4` and `R3` are free; greedy picks `P4` (`PLB, L`) because `PLB` beats `REMOTE`.
2. Five minutes later, Flight `F_L` (size `L`, `07:05Z–08:30Z`) arrives while `R5` (`REMOTE, L`) is occupied.
3. Because `F_M` is sitting on `P4` and `F_L` cannot fit `R3` (`M`), **`F_L` becomes `unassigned`**.

A global optimizer would assign `F_M -> R3 (REMOTE, M)` and `F_L -> P4 (PLB, L)`, assigning **both** flights (`100%` vs `50%` assignment rate here). This exact scenario is encoded in `tests/test_allocator.py::test_greedy_size_upgrade_blocking_example`.

---

## 6. Outputs & Metrics

All metrics are computed over the **`06:00:00Z–12:00:00Z` (`360`-minute)** window on **`2027-01-15`**:

| Metric | Formula | Included Scope & Denominator | Observed (`data/`) |
|---|---|---|---|
| **Assignment Rate** | `assigned_flights / total_valid_flights` | All valid flights (`30 / 36`) | **`0.8333`** (`83.33%`) |
| **PLB Share** | `plb_assigned_flights / assigned_flights` | Assigned flights only (`17 / 30`) | **`0.5667`** (`56.67%`) |
| **Overall Occupancy Rate** | `sum(occupied_minutes) / (total_valid_stands * 360)` | Physical block time (`dep - arr`, excluding buffer) over `9 * 360 = 3240` stand-minutes (`1524 / 3240`) | **`0.4704`** (`47.04%`) |
| **Per-Stand Occupancy** | `stand_occupied_minutes / 360` | Physical block time per stand over `360` min | `0.2000` (`R2`) to `0.6528` (`R3`) |
| **Data Rejection Rate** | `dropped_flight_rows / total_flight_rows` | All rows in `flights.csv` (`8 / 44`; combined w/ stands: `8 / 53 = 0.1509`) | **`0.1818`** (`18.18%`) |
| **Peak Concurrent Demand** | Exact half-open `[arr, dep)` sweep-line max | Valid flights within `[06:00Z, 12:00Z]`; departures processed before arrivals at identical timestamps | **`12`** aircraft (`08:30Z–08:33Z`) |
| **Turnaround Gap (Min / Avg)** | `next.arrival - prev.departure` on same stand | Consecutive assigned flight pairs per stand | **`15.0`m min / `32.33`m avg** |
| **Remote Stand Pax (Est.)** | `sum(pax_by_size[size])` across `REMOTE` flights (`remote_pax / total_assigned_pax`) | Assigned `REMOTE` flights (`4 S, 7 M, 2 L` using `80/160/300` proxy) | **`~2,040` pax (`48.11%`)** |
| **PLB Stand Usage** | `sum(plb_occupied_min) / (num_plb_stands * 360)` + PLB est. pax | Physical block time across `4` PLB stands (`820 / 1,440` min) + `17` PLB flights (`10 S, 5 M, 2 L`) | **`56.94%` occ. (`~2,200` pax / `51.89%`)** |

*(Note: `6` valid flights were `unassigned` during peak contention—`FL013`, `FL015`, `FL016`, `FL017`, `FL023`, and `FL029`.)*

---

## 7. Assumptions & What Breaks If False

1. **Static, known schedule:** Assumes `arrival_time` and `departure_time` are fixed at planning time. *Breaks if:* incoming flights suffer airborne/ground delays, causing ripple conflicts across tight `15`-minute turnarounds.
2. **Uniform 15-minute buffer across aircraft sizes:** Assumes `S`, `M`, and `L` require the same `15`-minute clearance. *Breaks if:* widebodies (`L`) need longer tow-out/pushback and FOD checks (e.g., `25–30` minutes).
3. **No aircraft towing / split stands:** Assumes one flight occupies a single stand for its entire turnaround. *Breaks if:* long-ground widebodies are towed from a `PLB` to a `REMOTE` stand mid-stay to free contact gates.
4. **Stand independence (no wingspan adjacency / MARS rules):** Assumes assigning `P4` (`L`) has no effect on neighboring `P3`. *Breaks if:* an airport uses Multi-Aircraft Ramp System (MARS) stands where one `L` blocks two adjacent `S/M` positions.
5. **Strict single-window containment:** Assumes flights must both arrive at/after `06:00Z` and depart at/before `12:00Z`. *Breaks if:* overnight/carry-over aircraft from before `06:00Z` are still parked on stands at window start.
6. **100% stand availability:** Assumes all stands in `stands.csv` are serviceable throughout the 6-hour window without maintenance closures.
7. **Size-tier passenger estimates:** Because `flights.csv` omits a manifest passenger column, `Remote Stand Pax (Est.)` and `PLB` passenger counts use centralized aircraft-size averages in `config.py` (`S=80`, `M=160`, `L=300`). *Breaks if:* load factors vary sharply across routes or charter/regional fleets, in which case an exact `passenger_count` input column is needed.

---

## 8. Use of AI

- **Tools used:** Gemini (for breaking down the specification, designing the module architecture, and auditing the implementation plan for edge cases) and Antigravity (for implementing the Python modules, test suite, optional `static/index.html` dashboard, and `README.md` based on the approved plan).
- **What I caught and adjusted from the initial plan:**
  - Sanitized `csv.DictReader`'s `None` key (produced when a malformed CSV row has extra columns) to `"_extra_columns"` in `loader.py` so Pydantic `dict[str, Any]` validation on `DataIssue.raw_row` never fails.
  - Updated the synthetic planning date from a past date (`2026-06-15`) to `2027-01-15`.
  - Typed `peak_demand_window_start` and `peak_demand_window_end` as `datetime | None = None` in `MetricsResponse` so empty flight schedules serialize cleanly on `GET /metrics`.
  - Clarified `GET /allocations?status=` semantics so `total_flights`, `assigned_count`, and `unassigned_count` always reflect the full valid schedule and remain consistent with `GET /metrics`.
- **What I verified myself:** Reviewed the overall architecture, CSV validation rules, greedy allocation constraints and preferences, metric definitions, live responses across all 4 API endpoints, and the `http://127.0.0.1:8000/` operational dashboard.

---

## 9. What I Would Do Next With 1 More Day

1. **Exact Optimization Solver (MILP / OR-Tools CP-SAT):** Replace or warm-start the greedy pass with an exact interval-scheduling formulation minimizing `unassigned` penalties first, then maximizing `PLB` usage and minimizing size-mismatch (`L` stand used by `S`/`M`).
2. **Stand Closures & Tow/Split Operations:** Support scheduled maintenance blackouts per stand and split `arrival -> tow -> remote -> tow -> departure` turnarounds for long ground stays.
3. **MARS / Adjacency Constraints & Size-Dependent Buffers:** Model incompatible stand-pair rules and configurable buffer matrices `(prev_size, next_size) -> buffer_minutes`.
4. **Rolling-Horizon Re-allocation & Delay Sensitivity:** Add an endpoint or simulation mode that perturbs arrivals by `±15` minutes to measure schedule robustness and knock-on conflicts.
5. **Persistent Store & Operational Tooling:** Back state with SQLite/PostgreSQL and add a lightweight Gantt timeline view for airport planners.
