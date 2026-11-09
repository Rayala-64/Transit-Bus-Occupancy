# PHASE 1 PRD: GTFS Data Preparation & Realistic Transit Simulation

**Project:** Real-Time Public Transport Occupancy Prediction & Agentic Transit Intelligence  
**Scope:** Static BMTC GTFS ingestion, relational data modeling, GPS route interpolation, and deterministic vehicle + passenger-flow simulation.

> **Legend:** `[Doc]` = Derived from Phase-1 presentation & Master PRD | `[Rec]` = Architectural & mathematical recommendation for prototype implementation.

---

## 1. Static Transit Network Dataset (BMTC GTFS)

> **Important Constraint `[Doc]`:** GTFS provides static schedule and geographic network topology only. It is **not** a live GPS or passenger occupancy feed. All dynamic telemetry and passenger counts are synthetically generated over this real network.

### 1.1 GTFS Files & Relationships
| File | Primary Key(s) | Foreign Key(s) | Purpose in Phase 1 |
| :--- | :--- | :--- | :--- |
| `routes.txt` | `route_id` | — | Identifies bus lines (e.g., `route_short_name` like `335-E`, `500-D`). |
| `stops.txt` | `stop_id` | — | Physical bus stops with `stop_name`, `stop_lat`, and `stop_lon`. |
| `trips.txt` | `trip_id` | `route_id`, `service_id`, `shape_id` | Links a route to a specific scheduled run and its geometric path (`shape_id`). |
| `stop_times.txt` | `(trip_id, stop_sequence)` | `trip_id`, `stop_id` | Ordered sequence of stops visited on a trip, plus scheduled arrival/departure times. |
| `shapes.txt` | `(shape_id, shape_pt_sequence)` | — | Dense polyline coordinates (`shape_pt_lat`, `shape_pt_lon`) defining road curvature. |
| `calendar.txt` | `service_id` | — | Weekly operating days (Mon–Sun binary flags) for filtering active weekday trips. |
| `calendar_dates.txt` | `(service_id, date)` | `service_id` | Service exceptions (holidays/special schedules). |

### 1.2 Relational Data Model (TimescaleDB / PostgreSQL Static Tables) `[Rec]`
```text
[gtfs_routes] (1) ──────< (M) [gtfs_trips] (1) ──────< (M) [gtfs_stop_times] (M) >────── (1) [gtfs_stops]
   route_id (PK)                 trip_id (PK)                 trip_id (FK)                     stop_id (PK)
   route_short_name              route_id (FK)                stop_sequence                    stop_name
   route_long_name               shape_id (FK)                stop_id (FK)                     stop_lat, stop_lon
                                      │                       shape_dist_traveled_m
                                      ▼
                              [gtfs_shapes]                   [sim_vehicle_assignments]
                                 shape_id (PK)                   vehicle_id (PK)
                                 shape_pt_sequence (PK)          vehicle_name
                                 shape_pt_lat, shape_pt_lon      route_id (FK), trip_id (FK)
                                 cum_dist_m                      total_capacity, seated_capacity
```

### 1.3 Route Extraction & Distance Derivation Pipeline `[Doc]/[Rec]`
1. **Route Selection:** Select **3 high-frequency BMTC corridors** (e.g., Majestic–Whitefield, Silk Board–Hebbal, Banashankari–ITPL).
2. **Representative Trip Filtering:** For each route, select 1 canonical outbound `trip_id` with full `shape_id` coverage and slice/sample **15 sequential stops** (`stop_sequence` $1 \dots 15$) to match the Phase-1 EDA baseline ($3 \times 15 = 45$ stops).
3. **Deriving Road Distances (Haversine Fallback):** Many Indian GTFS feeds omit `shape_dist_traveled`. We compute segment distance $\Delta d$ between consecutive shape points $(lat_1, lon_1)$ and $(lat_2, lon_2)$ using the Haversine formula:
   $$\Delta d = 2R \arcsin\left(\sqrt{\sin^2\left(\frac{\Delta \phi}{2}\right) + \cos(\phi_1)\cos(\phi_2)\sin^2\left(\frac{\Delta \lambda}{2}\right)}\right)$$
   where $R = 6,371,000\text{ m}$. Cumulative distance $D_k = \sum_{i=1}^{k} \Delta d_i$ is stored on every shape vertex, and each stop in `stop_times` is snapped to its nearest shape vertex distance $D_{\text{stop}}$.

---

## 2. Vehicle Simulation Specification

### 2.1 Fleet Setup & State Attributes `[Doc]`
* **Fleet Size:** 3 routes $\times$ 10 buses/route = **30 active buses** (`BMTC_R1_01` to `BMTC_R3_10`), staggered evenly by headway along each route.
* **Bus State Object:** `vehicle_id`, `vehicle_name`, `route_id`, `trip_id`, `latitude`, `longitude`, `speed_kmph`, `current_stop_id`, `next_stop_id`, `stop_sequence`, `event_timestamp`, `delay_sec`, `vehicle_status` (`IN_TRANSIT`, `AT_STOP`, `COMPLETED`).

### 2.2 GPS Interpolation Along Route Shapes `[Rec]`
To avoid unrealistic straight-line jumps or random off-road coordinates, buses move strictly along `shapes.txt` polylines using **1D Cumulative Distance Interpolation**:
1. **Advance Distance:** On each simulation tick $\Delta t$ (seconds), if `vehicle_status == IN_TRANSIT`:
   $$d_{\text{new}} = d_{\text{current}} + \left(\frac{v_{\text{kmph}}}{3.6}\right) \cdot \Delta t$$
2. **Locate Shape Segment:** Find the unique shape segment $[k, k+1]$ where $D_k \le d_{\text{new}} \le D_{k+1}$, and calculate the interpolation ratio $\alpha$:
   $$\alpha = \frac{d_{\text{new}} - D_k}{D_{k+1} - D_k}, \quad \alpha \in [0, 1]$$
3. **Interpolate Coordinates:**
   $$lat = lat_k + \alpha (lat_{k+1} - lat_k), \quad lon = lon_k + \alpha (lon_{k+1} - lon_k)$$
4. **Stop Arrival, Dwell Time & Delay:**
   * When $d_{\text{new}} \ge D_{\text{next\_stop}}$, snap bus to the stop coordinates, set `vehicle_status = AT_STOP`, and trigger the **Passenger Simulator**.
   * Hold bus at stop for configurable `dwell_time_sec` ($15\text{--}45\text{ s}$, scaled by boarding+alighting volume).
   * Update `delay_sec` = $(\text{actual\_elapsed\_time} - \text{scheduled\_elapsed\_time}) + \epsilon$, where $\epsilon \sim \mathcal{N}(0, \sigma^2)$ models minor traffic jitter.

---

## 3. Passenger-Flow Simulation Specification

### 3.1 Occupancy State Equation & Hard Constraints `[Doc]`
At every stop arrival $t$, occupancy updates deterministically via:
$$O(t) = O(t-1) + \text{Boarding}(t) - \text{Alighting}(t)$$

**Enforced Order of Operations (Strict Constraints):**
1. **Alighting Bound:** Raw alighting $A_{\text{raw}}$ is sampled, then clamped so passengers leaving never exceed those on board:
   $$\text{Alighting}(t) = \min\big(O(t-1),\ \max(0, A_{\text{raw}})\big)$$
2. **Available Capacity:** Intermediate occupancy is $O_{\text{mid}} = O(t-1) - \text{Alighting}(t)$. Remaining space is:
   $$C_{\text{avail}} = C_{\text{total}} - O_{\text{mid}}$$
   *(Terminal Rule: At the final stop `stop_sequence == 15`, $\text{Alighting}(t) = O(t-1)$ and $\text{Boarding}(t) = 0$).*
3. **Boarding Bound:** Raw boarding $B_{\text{raw}}$ is sampled, then clamped to available space:
   $$\text{Boarding}(t) = \min\big(C_{\text{avail}},\ \max(0, B_{\text{raw}})\big)$$
4. **Seated vs. Standing Split:** Given $C_{\text{total}} = 60$ (`seated_capacity` $C_{\text{seat}} = 40$, `standing_capacity` $= 20$):
   $$\text{seated} = \min\big(O(t), C_{\text{seat}}\big), \quad \text{standing} = \max\big(0, O(t) - C_{\text{seat}}\big)$$

### 3.2 Demand Regimes & Stop-Position Multipliers `[Doc]/[Rec]`
Boarding and alighting counts are drawn from a seeded Poisson distribution $\text{Poisson}(\lambda)$ using `numpy.random.default_rng(seed)` where $\lambda = \lambda_{\text{base}} \times M_{\text{time}} \times M_{\text{stop}}$:

* **Time-of-Day Multipliers ($M_{\text{time}}$) — matching Phase-1 EDA ($56.4\%$ peak vs $19.5\%$ off-peak):**
  * **Morning Peak (08:00–10:00):** $M_{\text{time}} = 2.4$
  * **Afternoon (12:00–16:00):** $M_{\text{time}} = 1.2$
  * **Evening Peak (17:00–19:30):** $M_{\text{time}} = 2.5$
  * **Off-Peak (All other hours):** $M_{\text{time}} = 0.6$
* **Stop-Position Multipliers ($M_{\text{stop}}$ across 15 stops):**
  * **Origin/Feeder Stops (1–5):** High boarding ($1.5\times$), low alighting ($0.3\times$).
  * **Mid-Corridor Transfer Hubs (6–10):** High boarding ($1.4\times$) and moderate alighting ($1.0\times$).
  * **Destination/Tech-Park Stops (11–15):** Low boarding ($0.3\times$), high alighting ($1.8\times$).

---

## 4. Simulator Component Architecture & Folder Structure

### 4.1 Modular Design Decision `[Rec]`
All Phase 1 components are built as **separate Python classes/modules inside a single cohesive process** (`simulator/`), rather than separate microservices. This keeps local execution lightweight while preserving clean interfaces for unit testing and team collaboration.

```text
┌───────────────────────────────────────────────────────────────────┐
│                   SimulationController (Lifecycle)                │
│     [Start | Stop | Pause | Resume | Reset | Speed 1x/5x/10x]     │
└───────────────┬───────────────────────────────────┬───────────────┘
                │                                   │
                ▼                                   ▼
   ┌─────────────────────────┐         ┌─────────────────────────┐
   │      RouteManager       │         │     EventGenerator      │
   │ (Haversine & 1D Interp) │         │ (Schema + Defect Inject)│
   └────────────▲────────────┘         └────────────┬────────────┘
                │                                   │
   ┌────────────┴────────────┐                      ▼
   │     GTFSDataLoader      │         ┌─────────────────────────┐
   │ (Parse & Filter 3 Rts)  │         │   KafkaProducerClient   │
   └─────────────────────────┘         │ (Idempotent / Console)  │
                ▲                      └────────────▲────────────┘
                │                                   │
   ┌────────────┴───────────────────────────────────┴────────────┐
   │          VehicleSimulator  ◄───►  PassengerSimulator        │
   │       (30 Bus State Machines)   (Seeded Poisson & Bounds)   │
   └─────────────────────────────────────────────────────────────┘
```

### 4.2 Phase 1 Folder Structure
```text
bmtc-transit-intelligence/
├── config/
│   └── sim_config.yaml          # Routes, fleet size (30), seed (42), speed (1x/10x), defect rates
├── data/
│   ├── gtfs_raw/                # Raw BMTC GTFS .txt files
│   └── gtfs_processed/          # Extracted 3 routes, 45 stops, cumulative shape distances (.parquet/.csv)
├── simulator/
│   ├── __init__.py
│   ├── gtfs_loader.py           # Parses GTFS, calculates Haversine distances, snaps stops to shapes
│   ├── route_manager.py         # Provides O(1)/O(log N) coordinate lookup by distance traveled
│   ├── vehicle_sim.py           # Tracks bus position, speed, delay, dwell timer, and stop transitions
│   ├── passenger_sim.py         # Enforces O(t) equation, capacity bounds, and Poisson demand regimes
│   ├── event_generator.py       # Wraps states into standardized JSON schemas + optional defect injection
│   ├── kafka_publisher.py       # Confluent/kafka-python producer wrapper with dry-run console mode
│   └── controller.py            # CLI / API controller supporting start, pause, resume, reset, speed
└── tests/
    └── test_phase1_sim.py       # Unit tests for interpolation, capacity bounds, and schema validation
```

---

## 5. Standardized JSON Event Schemas

> **Time Semantics `[Doc]`:** Every schema explicitly separates `event_timestamp` (**Event Time**: when the physical/simulated event occurred in the simulation clock) from ` ingested_at` (**Processing/Ingestion Time**: wall-clock UTC time when the message was emitted/processed).

### 5.1 Vehicle Telemetry (`topic: vehicle-telemetry`, `key: vehicle_id`)
```json
{
  "event_id": "evt_tel_9f8a7b6c",
  "event_type": "VEHICLE_TELEMETRY",
  "schema_version": "1.0",
  "event_timestamp": "2026-11-08T08:30:10Z",
  "ingested_at": "2026-11-08T08:30:10.120Z",
  "vehicle_id": "BMTC_R1_01",
  "vehicle_name": "KA-01-F-4512",
  "route_id": "ROUTE_335E",
  "trip_id": "TRIP_335E_MORN_01",
  "latitude": 12.97189,
  "longitude": 77.64115,
  "speed_kmph": 26.4,
  "current_stop_id": "STOP_INDIRANAGAR",
  "next_stop_id": "STOP_DOMLUR",
  "stop_sequence": 6,
  "delay_sec": 35,
  "vehicle_status": "IN_TRANSIT"
}
```

### 5.2 Passenger Flow (`topic: passenger-flow`, `key: vehicle_id`)
```json
{
  "event_id": "evt_pax_3c4d5e6f",
  "event_type": "PASSENGER_FLOW",
  "schema_version": "1.0",
  "event_timestamp": "2026-11-08T08:32:00Z",
  "ingested_at": "2026-11-08T08:32:00.085Z",
  "vehicle_id": "BMTC_R1_01",
  "route_id": "ROUTE_335E",
  "trip_id": "TRIP_335E_MORN_01",
  "stop_id": "STOP_DOMLUR",
  "stop_sequence": 7,
  "boarding_count": 11,
  "alighting_count": 4,
  "previous_occupancy": 45,
  "current_occupancy": 52,
  "total_capacity": 60,
  "available_capacity": 8,
  "seated_passengers": 40,
  "standing_passengers": 12
}
```

### 5.3 Occupancy State (`topic: occupancy-state`, `key: vehicle_id` — Downstream Spark Output)
```json
{
  "event_id": "evt_occ_7a8b9c0d",
  "event_type": "OCCUPANCY_STATE",
  "schema_version": "1.0",
  "event_timestamp": "2026-11-08T08:32:00Z",
  "processed_at": "2026-11-08T08:32:01.400Z",
  "vehicle_id": "BMTC_R1_01",
  "route_id": "ROUTE_335E",
  "stop_id": "STOP_DOMLUR",
  "stop_sequence": 7,
  "current_occupancy": 52,
  "total_capacity": 60,
  "occupancy_pct": 86.67,
  "crowding_level": "CRITICAL",
  "delay_sec": 40
}
```

### 5.4 Prediction (`topic: predictions`, `key: vehicle_id` — Downstream LightGBM Output)
```json
{
  "event_id": "evt_prd_1e2f3a4b",
  "event_type": "OCCUPANCY_PREDICTION",
  "schema_version": "1.0",
  "event_timestamp": "2026-11-08T08:32:00Z",
  "processed_at": "2026-11-08T08:32:01.650Z",
  "vehicle_id": "BMTC_R1_01",
  "route_id": "ROUTE_335E",
  "current_stop_sequence": 7,
  "target_stop_id": "STOP_HAL_MAIN",
  "target_stop_sequence": 8,
  "predicted_occupancy": 55,
  "predicted_occupancy_pct": 91.67,
  "predicted_crowding_level": "CRITICAL",
  "model_version": "lgbm_v1"
}
```

### 5.5 Alerts (`topic: alerts`, `key: route_id` — Downstream Alert Output)
```json
{
  "event_id": "evt_alt_5b6c7d8e",
  "event_type": "TRANSIT_ALERT",
  "schema_version": "1.0",
  "event_timestamp": "2026-11-08T08:32:00Z",
  "processed_at": "2026-11-08T08:32:01.700Z",
  "alert_id": "alt_0091",
  "route_id": "ROUTE_335E",
  "vehicle_id": "BMTC_R1_01",
  "stop_id": "STOP_DOMLUR",
  "alert_type": "OVERCROWDING_THRESHOLD",
  "severity": "HIGH",
  "occupancy_pct": 86.67,
  "predicted_occupancy_pct": 91.67,
  "message": "Bus BMTC_R1_01 exceeded 85% occupancy at STOP_DOMLUR (86.7%, predicted 91.7% at next stop)."
}
```

* **Field Dictionary Summary:**
  * `event_id`: Unique UUID/hash used by Spark for `dropDuplicates(["event_id"])`.
  * `event_type` & `schema_version`: Enables schema validation and forward compatibility.
  * `crowding_level`: Categorical tier (`LOW` $<50\%$, `MODERATE` $50\text{--}74\%$, `HIGH` $75\text{--}84\%$, `CRITICAL` $\ge 85\%$).

---

## 6. Implementation Sequence & Acceptance Criteria

### 6.1 Step-by-Step Implementation Sequence
1. **Step 1 — Config & GTFS Preprocessor (`gtfs_loader.py`):** Parse BMTC GTFS files, extract 3 routes with 15 stops each, compute cumulative Haversine shape distances, and export clean reference files.
2. **Step 2 — Route Manager (`route_manager.py`):** Implement linear interpolation $d \rightarrow (lat, lon)$ and stop distance lookup.
3. **Step 3 — Passenger Simulator (`passenger_sim.py`):** Implement seeded Poisson demand generators and strict capacity/alighting clamping.
4. **Step 4 — Vehicle Simulator (`vehicle_sim.py`):** Implement the 30-bus state machine (movement, stop arrival, dwell time, trip turnaround).
5. **Step 5 — Event Generator & Controller (`event_generator.py`, `controller.py`):** Wrap outputs into validated Pydantic/JSON schemas, add configurable defect injection (duplicate/late events), and expose CLI controls (`start`, `pause`, `resume`, `reset`, `speed`).

### 6.2 Test Cases & Acceptance Criteria
| Test ID | Test Case | Acceptance Criterion |
| :--- | :--- | :--- |
| **TC-01** | **GTFS Integrity** | Exactly 3 routes and 15 ordered stops per route loaded; cumulative shape distances strictly increase ($D_{k+1} \ge D_k$). |
| **TC-02** | **On-Route GPS Geometry** | 100% of interpolated bus `(lat, lon)` points lie within $< 5\text{ meters}$ cross-track distance of the GTFS `shapes.txt` polyline. |
| **TC-03** | **Occupancy Invariants** | Across 10,000 simulated stop events: $0 \le O(t) \le 60$, $\text{Alighting}(t) \le O(t-1)$, $\text{Boarding}(t) \le C_{\text{avail}}$, and $\text{seated} + \text{standing} == O(t)$. |
| **TC-04** | **Deterministic Reproducibility** | Running the simulator twice with `seed=42` produces identical sequences of `boarding_count`, `alighting_count`, and coordinates. |
| **TC-05** | **Peak vs. Off-Peak Realism** | Simulated 24-hour run exhibits clear bimodal peaks around 08:00–09:00 and 17:00–18:00 matching Phase-1 EDA distributions. |

---

## 7. Approved Amendments (2026-11-08) — THESE OVERRIDE ANY CONFLICTING TEXT ABOVE

> All numeric values below are **synthetic simulation assumptions**, not measured BMTC data, unless GTFS data says otherwise.

### 7.1 Decisions
| # | Decision |
| :--- | :--- |
| A1 | Phase 1 §5 schemas are the source of truth (Master PRD §5 JSON examples are illustrative only). |
| A2 | IDs: `vehicle_id` = `BMTC_R1_01`…`BMTC_R3_10`. Crowding levels: `LOW` (<50%), `MODERATE` (50–74%), `HIGH` (75–84%), `CRITICAL` (>=85%). **Superseded 2026-11-09 by Phase 3 PRD D4: three levels, `LOW` (<50%), `MODERATE` (50–84%), `HIGH` (>=85%).** The simulator never emitted this field, so no Phase 1 code changes. |
| A3 | The 3 routes are **fixed in `config/sim_config.yaml`** (not UI-selectable). They must be round-trip routes with GTFS `direction_id` 0 and 1, each with its own `shape_id`/`trip_id`. |
| A4 | Each bus runs outbound (direction 0) then inbound (direction 1) and repeats. Each leg has its own `trip_id`. Occupancy resets to 0 at each leg end (terminal rule applies at the last stop of every leg; see A5). |
| A5 | **(Revised 2026-11-08)** The "15 stops" limit is **removed**. Each direction uses **all stops** in its representative GTFS trip (N_out, N_in may differ per route). Every "15" / "stop_sequence == 15" in this PRD means "the last stop of the leg". |
| A9 | **Fixed routes (GTFS route_id → name):** `1097` V-335E Kadugodi ⇔ Kempegowda Bus Station; `1066` 500-D Central Silk Board ⇔ Hebbala Bridge; `1695` V-500CA ITPL ⇔ Banashankari Bus Station. Feed: unofficial community feed Vonter/bmtc-gtfs (from Namma BMTC app). |
| A10 | **Stop-position multipliers** become relative bands: first 1/3 of stops in a leg = origin/feeder (board 1.5, alight 0.3); middle 1/3 = hub (board 1.4, alight 1.0); last 1/3 = destination (board 0.3, alight 1.8). These values are unchanged by the recalibration (A28). |
| A11 | **Fleet size:** 10 simulated buses per route (30 total) is a synthetic, scaled-down choice. GTFS shows roughly 21 (V-335E), 43 (500-D), 32 (V-500CA) trips in progress at peak (~96 buses), so 10 per route is about 1/3 to 1/4 of the real peak. |
| A12 | Always open GTFS files with `encoding="utf-8"` (route names contain `⇔`). |
| A13 | **Stop placement** replaces "nearest shape vertex" (§1.3): each stop is projected onto the line between shape points, searching forward only. Shape points can be over 1 km apart, so the nearest vertex could be 525 m away; projection brings the worst case to 84 m. |
| A14 | Representative trip = most common stop pattern, then most common shape, then lowest `trip_id`. Trips with fewer than 2 stops are ignored. Only trips running Monday–Friday are used. |
| A15 | `route_id` in events is the GTFS id (e.g. `1097`), so it joins directly to the GTFS tables. `ROUTE_335E` in §5 is illustrative. |
| A16 | `event_timestamp` holds the simulated local clock labelled `Z`, matching the §5 examples (`08:30:10Z` is a morning-peak event). Read `hour_of_day` straight from it. A UI must not convert it to IST, or 08:30 would display as 14:00. |
| A6 | `direction_id` (0/1) is **added** to `VEHICLE_TELEMETRY` and `PASSENGER_FLOW` events (and occupancy/prediction/alert events where stop_sequence appears). |
| A7 | Physical stops (unique `stop_id`) are distinguished from directional stop visits (`route_id, direction_id, stop_sequence`). Loader reports both counts (currently 181 physical stops, 248 directional visits). |
| A8 | Simulation tick = 5 s simulated time; one telemetry event per bus per tick; passenger-flow events only at stops. Start time is configurable. `event_timestamp` = simulated time (today's date); `ingested_at` = wall clock. |
| A17 | **Bus position at a stop:** the bus stays on the route line at the point nearest the stop, and is not moved to the stop's own coordinates (§2.2 step 4). This keeps TC-02 true, since 16% of stops are more than 5 m off the line. |
| A18 | **Delay baseline:** the real GTFS timetable (`scheduled_offset_sec`) replaces the 25 km/h formula. Each leg's schedule starts when the bus leaves the first stop, so delay does not pile up across legs. |
| A19 | **First terminal:** direction 0 is the GTFS direction 0. On V-335E it starts at Majestic (Kempegowda Bus Station). |
| A20 | **Terminal layover:** 120 s (`schedule.layover_sec`) after the last stop's dwell. The bus reports `COMPLETED` during the layover. |
| A21 | **Speed calibration:** each leg's off-peak base speed is solved at start-up so that its expected journey time equals its GTFS time. Peak mean speed = base * `peak_slowdown` (0.88, synthetic). Reason: the original 15/25 km/h gave journeys of 127-151 min at peak and 80-94 min off-peak against 90-105 min in the timetable, while the timetable itself is only up to about 15% longer at peak (500-D). |
| A22 | **Staggering:** bus `i` of a route waits `(i // 2) * 2 * cycle / buses` before its first departure; even-numbered buses (index 0, 2, ...) start in direction 0 and odd ones in direction 1. This spreads the buses evenly around the round trip. A bus sends no events before its first departure. |
| A23 | The passenger simulator runs when the bus **arrives** at a stop (§2.2), so the `PASSENGER_FLOW` event carries the arrival time. |
| A24 | **Warm-up:** the controller first runs a silent warm-up (about 2.9 simulated hours, the time for the last staggered bus to leave). No events are emitted, and all 30 buses are in service at `start_time`. |
| A25 | **Defects:** each event gets at most one defect. A late event keeps its `event_timestamp` and gets a new `ingested_at` when released. Defect draws use their own random stream, separate from the buses. |
| A26 | **Controller commands** are queued and applied between ticks. Speed only changes the wait between ticks, so 1x, 5x and 10x produce the same events. `reset` restarts from the seed. |
| A27 | **Demand calibration** (`tools/calibrate_demand.py`): an observation is one in-service bus at one tick (terminal layovers excluded). It tunes `lambda_base` (peak) and `off_peak_multiplier` (off-peak); `alighting_rate` stays 0.12. **Final values:** `lambda_base` 2.453, `off_peak_multiplier` 0.15. The calibration's "peak" is clock hours 08-09 and 17-18 only. The first version used wider demand periods (08-10 at 2.4x, 17-19:30 at 2.5x), so the busiest hours (09, 18) counted as off-peak and the tuner had to make every quiet hour almost empty (`off_peak_multiplier` 0.026, about 1% occupancy). **Fix (2026-11-09):** the periods are split at the window edge into `morning_peak` 08-09 (2.4x), `morning_shoulder` 09-10 (1.2x), `evening_peak` 17-18 (2.5x) and `evening_shoulder` 18-19:30 (1.2x). The afternoon (12-16, 1.2x) is unchanged. The shoulders keep `is_peak: true`, so the traffic slowdown (A21) still covers 08-10 and 17-19:30. The shoulder value 1.2 reuses the afternoon value. |
| A28 | **Crowded share (resolved):** with the first version, 10.1% of observations were at least 85% full against a 3.5% reference. Stop-band analysis showed 62% of crowded observations at hub stops, 37% at origin stops and 1% at the destination. Lowering origin boarding 1.5 to 1.0 gave 10.5%, and lowering origin and hub boarding to 1.0 gave 9.8%, so the stop-position multipliers (A10) are unchanged. The real cause was the period/window mismatch in A27: hours 09 and 18 were 56-61% crowded. After the split the share is 5.9% (seed 42; 5.4-5.9% for seeds 7, 99, 2026), inside the 3.5 +/- 5 tolerance. TC-10 still tests only the peak and off-peak targets; the crowded share is also tested separately. |
| A29 | `schedule.nominal_dwell_sec` is 19 (the measured all-day mean dwell is 18.9 s; it was 20, then 18 when the mean was 17.7 s), so the speed calibration (A21) matches the real dwell. Peak journeys are 16-21% longer than off-peak: about 12% from slower speed and the rest from longer dwell at busy stops. |
| A30 | **Known observations (not bugs).** (1) Delay outliers: end-of-leg delay is up to +24 min at stops (+33 min seen once on a 105-min leg) and always on legs that run through the evening peak. Mean dwell on those legs is about 22 s against 19 s nominal and the peak speed is 12% below base; delay correlates 0.67 with dwell above nominal. About 1 leg in 400. (2) Terminal position jump: up to 202 m (V-335E at Kadugodi; 0, 9, 1, 75, 50 m elsewhere) when a bus starts its next leg, because GTFS uses different physical stops for the two directions at a terminal. It happens in the layover-to-next-leg transition; stop sequence, progress and occupancy are unaffected. |

### 7.2 Formulas (defaults live in config)
Each bus has its own RNG seeded from `(seed, bus_index)` so results do not depend on processing order.

| Item | Formula | Defaults |
| :--- | :--- | :--- |
| Speed (drawn once per segment between stops) (revised by A21) | v = clamp(N(mu_t, sigma), 5, 40) km/h | mu = leg base speed off-peak, base speed * 0.88 at peak; sigma = 4 |
| Boarding | B_raw ~ Poisson(lambda_base * M_time * M_stop_board) | lambda_base set by calibration (start 3.0) |
| Alighting | A_raw ~ Poisson(alpha * O(t-1) * M_stop_alight) (no M_time) | alpha = 0.12 |
| Dwell time | dwell = clamp(d_min + k*(B + A), d_min, d_max), rounded up to a 5 s tick; no extra randomness | d_min=15 s, d_max=45 s, k=0.5 s/passenger |
| Scheduled time (revised by A18) | t_sched = leg departure + GTFS scheduled offset of the stop | from `route_stop_visits.csv` |
| Delay | delay = (t_actual - t_sched) + eps, eps ~ N(0, 10^2) s drawn per stop, not accumulated; 0 at the first stop of a leg | sigma = 10 s |

Calibration targets (synthetic, from EDA): peak (08–09, 17–18) mean occupancy ~56.4%, off-peak ~19.5%, ~3.5% of observations >=85%. Tolerance ±5 points.

### 7.3 Defect injection (off by default, on in demo mode)
5% duplicates (same `event_id` resent); 3% late (30–90 s); 0.5% very late (>120 s). `event_id = prefix + sha1(seed|type|counter)[:16]` for reproducibility. (Revised from `[:8]`: a 24-hour run has about 518,000 telemetry events, and 8 hex characters would give about 31 accidental collisions that Spark would drop as false duplicates.)

### 7.4 Additional acceptance tests
| Test ID | Acceptance Criterion |
| :--- | :--- |
| **TC-06** | Dwell always within 15–45 s, equals the formula, identical across two runs with the same seed. |
| **TC-07** | Speed always within 5–40 km/h. |
| **TC-08** | Each bus alternates direction 0,1,0,1…; occupancy is 0 after each leg end. |
| **TC-09** | Unique physical stops and directional visits are counted and reported; visits per direction equal the stop count of the chosen GTFS trip; stop sequences are strictly increasing. |
| **TC-10** | Calibration within ±5 points of peak and off-peak targets (the >=85% share is reported only; see A28). |
| **TC-11** | Measured defect rates within tolerance of configured rates. |

### 7.5 Project layout
Project root is the current folder. Layout: `config/`, `data/`, `docs/`, `simulator/` (with `models/` for Pydantic schemas), `infra/kafka/`, `tools/`, `tests/unit/`, `tests/integration/`.