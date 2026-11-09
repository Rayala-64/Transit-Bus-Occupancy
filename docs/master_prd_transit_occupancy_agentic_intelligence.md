# MASTER PRD: Real-Time Public Transport Occupancy Prediction & Agentic Transit Intelligence

**Academic Context:** Semester VII — Stream Processing and Analytics (`AI372IA`) & Agentic AI (`AI373TA`), RV College of Engineering.  
**Team:** Rayala Yuvaraj Vaishnav (`1RV23AI081`), Srikar Reddy Yettapu (`1RV22AI057`).

> **Legend:** `[Doc]` = Derived from uploaded Phase-1 slides, Kafka books, & RVCE syllabi | `[Rec]` = Architectural recommendation for a lightweight prototype.

---

## 1. Overview & Problem Statement
* **Problem `[Doc]`:** Bus occupancy changes continuously as vehicles move and passengers board/alight. Batch systems cannot track live state or handle streaming defects (late, out-of-order, or duplicate events).
* **Objective `[Doc]`:** Build an end-to-end streaming prototype for **3 Bengaluru BMTC routes (15 stops/route, 30 simulated buses)** that ingests live events via Kafka, maintains stateful occupancy and predicts short-horizon crowding (upcoming stop) via Spark & LightGBM, stores state in TimescaleDB, visualizes operations in Next.js/Leaflet, and provides a LangGraph Agentic AI assistant.
* **EDA Baseline `[Doc]`:** Peaks at 08:00–09:00 and 17:00–18:00 (mean occupancy $56.4\%$, with $3.5\%$ observations $\ge 85\%$) vs. off-peak ($19.5\%$).

---

## 2. Functional & Non-Functional Requirements
* **Functional `[Doc]`:**
  1. Parse real BMTC GTFS (`routes`, `stops`, `trips`, `stop_times`, `shapes`).
  2. Simulate 30 buses along route geometry; inject controlled data defects (duplicates, late arrivals).
  3. Stream events through 3-partition Kafka topics partitioned by `vehicle_id` (or `route_id`).
  4. Validate schemas, deduplicate (`event_id`), apply watermarks, update live occupancy, and compute windowed summaries in Spark Structured Streaming.
  5. Predict short-horizon occupancy using LightGBM and trigger crowding/delay alerts.
  6. Provide a LangGraph Agentic AI assistant using verified DB tools (no LLM math).
* **Non-Functional `[Doc]/[Rec]`:**
  * **Fault Tolerance:** Kafka disk retention + Spark checkpointing + TimescaleDB idempotent `UPSERT`s.
  * **Scalability Demo:** Scale consumer group `spark-occupancy` from $1 \rightarrow 3$ consumers to demonstrate partition rebalancing.
  * **Lightweight `[Rec]`:** Single `docker-compose.yml` running Kafka (KRaft mode, no ZooKeeper) and TimescaleDB.

---

## 3. System Architecture & End-to-End Data Flow

```text
[BMTC GTFS] ──► [Python Simulator] ──(JSON)──► [Kafka (KRaft, 3 Partitions)]
                                                            │
                                                            ▼
                                              [Spark Structured Streaming]
                                         (Dedup, Watermark, State, LightGBM)
                                                            │
                                    ┌───────────────────────┴───────────────────────┐
                                    ▼                                               ▼
                       [Kafka Downstream Topics]                              [TimescaleDB]
                  (occupancy-state, predictions, alerts)             (Hypertables & GTFS Reference)
                                                                                    │
                                                                                    ▼
[Next.js + Tailwind + Leaflet UI] ◄──(REST & WebSockets)──► [FastAPI Backend + LangGraph CWD Agent]
```

1. **Ingest:** Simulator reads GTFS, moves buses, generates boarding/alighting, and publishes JSON events to Kafka.
2. **Process:** Spark reads streams, drops duplicate `event_id`s within watermark windows, updates `occupancy = prev + board - alight`, and computes rolling window metrics.
3. **Predict & Alert:** Spark constructs lag/temporal features, runs LightGBM inference for the next stop, and flags alerts if occupancy $\ge 85\%$.
4. **Serve:** Spark writes to TimescaleDB and downstream Kafka topics. FastAPI pushes live state via WebSockets to Next.js and exposes DB tools to the LangGraph agent.

---

## 4. Technology Stack & Justification

| Layer | Technology | Justification |
| :--- | :--- | :--- |
| **Streaming** | Apache Kafka (KRaft) `[Doc]` | Durable commit log, replayability, partition ordering by `vehicle_id`. |
| **Processing** | Spark Structured Streaming `[Doc]` | Event-time watermarks, stateful aggregation, checkpoint recovery. |
| **ML Predictor** | LightGBM `[Doc]` | Fast tabular inference suitable for micro-batch stream scoring. |
| **Database** | TimescaleDB (PostgreSQL) `[Doc]` | Time-series hypertables + relational GTFS lookups. |
| **Backend** | FastAPI + WebSockets `[Doc]` | Async REST + real-time push; decouples Next.js from Kafka. |
| **Agentic AI** | LangGraph `[Doc]` | Matches `AI373TA` syllabus (CWD multi-agent workflow, tool calling, memory). |
| **Frontend** | Next.js + TS + Tailwind + Leaflet | Interactive map with OpenStreetMap polylines, live markers, and charts. |

---

## 5. Kafka Design & Event Schemas

* **Cluster Config `[Doc]`:** 3 Partitions per topic. Producer: `acks=all`, `enable.idempotence=true`, `linger.ms=10`. Consumer: `enable.auto.commit=false`, `CooperativeStickyAssignor`.

| Topic Name `[Doc]` | Key | Producer | Consumer Group | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `vehicle-telemetry` | `vehicle_id` | Simulator | `spark-occupancy` | Live GPS, speed, delay. |
| `passenger-flow` | `vehicle_id` | Simulator | `spark-occupancy` | Boarding & alighting counts at stops. |
| `occupancy-state` | `vehicle_id` | Spark | `fastapi-live` | Validated current occupancy & crowding level. |
| `predictions` | `vehicle_id` | Spark | `fastapi-live` | LightGBM upcoming stop forecasts. |
| `alerts` | `route_id` | Spark | `fastapi-live` | Overcrowding ($\ge 85\%$) and delay alerts. |

* **Core JSON Schemas `[Rec]`:**
  * `vehicle-telemetry`: `{"event_id": "evt_10001", "event_type": "VEHICLE_LOCATION", "vehicle_id": "BMTC_101", "route_id": "ROUTE_A", "trip_id": "TRIP_101", "latitude": 12.9762, "longitude": 77.5713, "speed_kmph": 28.5, "timestamp": "2026-11-07T10:30:00Z"}`
  * `passenger-flow`: `{"event_id": "evt_10002", "event_type": "PASSENGER_FLOW", "vehicle_id": "BMTC-01", "route_id": "ROUTE_A", "stop_id": "STOP_04", "boarding_count": 12, "alighting_count": 5, "previous_occupancy": 35, "current_occupancy": 42 "capacity": 60}, "timestamp": "2026-11-07T10:30:05Z" `

---

## 6. Database Design (TimescaleDB)

1. **`occupancy_state` (Hypertable on `event_time`) `[Doc]`:** `event_time`, `vehicle_id`, `route_id`, `stop_id`, `stop_sequence`, `current_occupancy`, `occupancy_pct`, `crowding_level` (`LOW`/`MODERATE`/`HIGH`; 3 levels, see Phase 3 PRD D4), `speed_kmh`, `delay_sec`. *Unique index on `(vehicle_id, event_time)` for idempotent writes.*
2. **`window_aggregate` (Hypertable on `window_start`) `[Doc]`:** `window_start`, `window_end`, `route_id`, `avg_occupancy_pct`, `total_boardings`, `total_alightings`, `max_delay_sec`.
3. **`predictions` (Hypertable on `prediction_time`) `[Doc]`:** `prediction_time`, `target_time`, `vehicle_id`, `route_id`, `target_stop_id`, `predicted_occupancy_pct`.
4. **`alerts` (Hypertable on `created_at`) `[Doc]`:** `alert_id`, `created_at`, `route_id`, `vehicle_id`, `stop_id`, `alert_type`, `severity`, `message`.
5. **Static GTFS Tables `[Rec]`:** `gtfs_routes`, `gtfs_stops`, `gtfs_shapes`.

---

## 7. API, WebSocket & Frontend Requirements

* **FastAPI Endpoints `[Rec]`:**
  * `GET /api/routes`: GTFS routes, stops, and map polylines.
  * `GET /api/fleet/live`: Latest telemetry and occupancy for all 30 buses.
  * `GET /api/routes/{id}/analytics`: Window aggregates and LightGBM predictions.
  * `GET /api/alerts`: Active crowding/delay alerts.
  * `POST /api/agent/chat`: User query $\rightarrow$ LangGraph response + tool execution trace.
  * `WS /ws/live`: Pushes bus movements, occupancy updates, and alerts every 2–3s.
* **Next.js Frontend Modules `[Doc]/[Rec]`:**
  1. **Leaflet Live Map:** Route shapes, stop markers, and moving buses color-coded by crowding ($<50\%$ Green, $50\text{--}84\%$ Amber, $\ge 85\%$ Red).
  2. **Analytics Drawer:** Current vs. predicted occupancy charts and stop-level forecasts.
  3. **Alert Ticker:** Live feed of overcrowding ($\ge 85\%$) and delay anomalies.
  4. **Agentic AI Assistant:** Chat UI displaying agent answers and underlying tool calls.

---

## 8. ML & Agentic AI Specification

* **LightGBM Model `[Doc]`:**
  * **Input Features:** `hour_of_day`, `stop_sequence`, `current_occupancy_pct`, `current_stop_boarding`, `current_stop_alighting`, `recent_net_flow`, `headway_sec`.
  * **Target:** `occupancy_pct` at upcoming stop
  * **Execution `[Rec]`:** Trained offline on simulated history; loaded in Spark `foreachBatch` for fast micro-batch scoring.
* **LangGraph Agentic AI (`AI373TA` CWD Architecture) `[Doc]/[Rec]`:**
  * **Pattern:** **Coordinator-Worker-Delegator (CWD)** with thread memory (`MemorySaver`).
  * **Coordinator Node:** Classifies intent and delegates to specialized workers.
  * **Fleet Analytics Worker:** Calls deterministic DB tools (`get_bus_status`, `get_stop_predictions`, `get_route_trends`).
  * **Operations & Alert Worker:** Calls `get_active_alerts` and recommends transit interventions (e.g., short-turning or dispatching a reserve bus when predicted occupancy $\ge 85\%$).

---

## 9. Testing, Viva Demos & Team Division

* **3 Mandatory Live Viva Demos `[Doc]`:**
  1. **Defect Handling:** Inject duplicate `event_id`s and late events; prove Spark watermarks and deduplication keep occupancy accurate.
  2. **Consumer Rebalance:** Scale consumer group `spark-occupancy` from $1 \rightarrow 3$ and show partition reassignment (`P0, P1, P2`).
  3. **Crash Recovery:** Kill Spark job while simulator runs; restart Spark and verify zero data loss or duplicate DB records via checkpoints.
* **Team Division & Contracts `[Rec]`:**
  * **Member 1 (Simulator & Kafka):** GTFS loader + Python simulator + Kafka producer. *Contract:* Valid JSON on input topics.
  * **Member 2 (Spark, ML & DB):** Spark streaming job + LightGBM + TimescaleDB schema. *Contract:* Populated hypertables.
  * **Member 3 (FastAPI, LangGraph & Next.js):** REST/WS APIs + LangGraph CWD agent + Leaflet UI. *Contract:* End-user dashboard & chat.

---

## 10. Timeline & Open Questions for Approval

* **Timeline (6 Weeks):** W1: Design & EDA $\rightarrow$ W2: Docker, DB & Simulator $\rightarrow$ W3: LightGBM & Spark Streaming $\rightarrow$ W4: FastAPI & LangGraph Agent $\rightarrow$ W5: Next.js & Leaflet UI $\rightarrow$ W6: Fault-tolerance demos & report.
* **Pending Decisions (Please Confirm):**
  1. **BMTC Routes:** Which 3 exact BMTC routes should we hardcode from GTFS?
  2. **LLM Provider:** Groq (Llama-3), Gemini API, OpenAI, or local Ollama for LangGraph?
  3. **Spark State:** Use `foreachBatch` with PostgreSQL/in-memory state (simpler on laptops) or `applyInPandasWithState`?
  4. **Simulator Speed:** Include a $1\times$ / $10\times$ speed toggle for quick peak-hour viva demonstrations?

---

## 11. Approved Amendments (2026-11-08)

* Phase 1 §5 event schemas and Phase 1 §7 / Phase 2 §8 amendments **override** the JSON examples and group names in §5 above (which are illustrative).
* BMTC routes: 3 **fixed** round-trip routes defined in `config/sim_config.yaml` (final choice pending GTFS data check). Simulator speed toggle (1x/5x/10x) is included (resolves open question 4).
* Crowding labels: `LOW` (<50%) / `MODERATE` (50-84%) / `HIGH` (>=85%). Changed from four levels on 2026-11-09 (Phase 3 PRD D4). Consumer groups: `spark-transit-pipeline`, `fastapi-live`.
* LLM provider and Spark state approach (open questions 2–3) remain open until Phase 3.