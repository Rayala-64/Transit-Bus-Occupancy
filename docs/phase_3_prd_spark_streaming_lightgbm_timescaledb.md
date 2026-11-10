# PHASE 3 PRD: Spark Structured Streaming, LightGBM Prediction & TimescaleDB

**Project:** Real-Time Public Transport Occupancy Prediction & Agentic Transit Intelligence  
**Academic Alignment:** `AI372IA` (Stream Processing & Analytics — Units II, III, V: In-flight analysis, event-time & watermarks, summarization, and long-term/in-memory storage).

> **Legend:** `[Doc]` = Derived from Phase-1 slides, Master PRD, & prompt constraints | `[Rec]` = Architectural recommendation for a lightweight, laptop-friendly prototype.

---

## 1. Phase 3 Architecture & Processing Flow

```text
[Kafka Input Topics: vehicle-telemetry | passenger-flow]
                           │
                           ▼  (readStream, startingOffsets="latest")
┌────────────────────────────────────────────────────────────────────────────┐
│                   Spark Structured Streaming Engine                        │
│  1. Parse & Validate JSON ──(Invalid)──► [Quarantine Log / Parquet Sink]   │
│  2. Event-Time Watermark (2 min) + Deduplication (.dropDuplicates(event_id))│
│  3. Windowed Aggregations (5-min tumbling / 1-min sliding route summaries) │
│  4. foreachBatch Stateful Processor:                                       │
│     • Update Bus State: O(t) = O(t-1) + B(t) - A(t), Headway & Net Flow    │
│     • Vectorized LightGBM Inference (Predict Next-Stop Occupancy %)        │
│     • Evaluate Alert Rules (Predicted or Current Occupancy >= 85%)         │
└──────────────────┬───────────────────────────────────────┬─────────────────┘
                   │ (Idempotent Batch UPSERT)             │ (Kafka Producer)
                   ▼                                       ▼
      [TimescaleDB Hypertables]             [Kafka Output Topics]
  (telemetry, pax_flow, occ_state,          (occupancy-state, predictions,
   window_agg, predictions, alerts)          alerts)
```

---

## 2. Spark Structured Streaming Specification

### 2.1 Stream Ingestion, Validation & Quarantine `[Doc]/[Rec]`
* **Ingestion:** Spark reads `vehicle-telemetry` and `passenger-flow` using `spark.readStream.format("kafka")`.
* **Schema Enforcement:** Raw Kafka `value` bytes are cast to UTF-8 strings and parsed via `from_json(col("value"), expected_schema)`.
* **Quarantine Strategy:** Any record where JSON parsing fails (`parsed_value IS NULL`), `event_id IS NULL`, `vehicle_id IS NULL`, or `current_occupancy < 0` is split from the main stream and appended to a local quarantine path (`data/quarantine/invalid_events/`) for inspection without halting the streaming query.

### 2.2 Event-Time, Watermarks & Deduplication `[Doc]`
* **Event Time vs. Processing Time:** All temporal operations strictly use `event_timestamp` (cast to `TimestampType`), never wall-clock `ingested_at`.
* **Watermark Configuration:** `.withWatermark("event_timestamp", "2 minutes")` allows late/out-of-order events up to 2 minutes behind the maximum observed `event_timestamp` to be processed accurately while bounding state memory.
* **Deduplication:** `.dropDuplicates(["event_id", "event_timestamp"])` removes simulator-injected duplicate packets within the 2-minute watermark window.

### 2.3 Stateful Occupancy, Feature Engineering & `foreachBatch` `[Rec]`
To keep execution fast and easy to debug on student laptops, per-stop stateful updates, ML scoring, and multi-sink writes occur inside a deterministic `foreachBatch(process_micro_batch, epoch_id)` handler:
1. **State Tracking:** Maintains the latest state per `vehicle_id` and per `(route_id, stop_id)`:
   * `current_occupancy_pct` $= \frac{O(t)}{C_{\text{total}}} \times 100$
   * `headway_sec` $= t_{\text{arrival}}(\text{bus}_i, \text{stop}_s) - t_{\text{arrival}}(\text{bus}_{i-1}, \text{stop}_s)$ (defaulting to scheduled headway $600\text{ s}$ if no prior bus visited stop $s$).
   * `recent_net_flow` $= \sum_{k=s-2}^{s} \big(\text{Boarding}(k) - \text{Alighting}(k)\big)$ over the last 3 stops visited by the bus.
2. **Windowed Route Aggregations:** A parallel streaming DataFrame computes 5-minute tumbling window summaries per `route_id` (`avg_occupancy_pct`, `total_boardings`, `total_alightings`, `max_delay_sec`) and writes to `window_aggregate`.

### 2.4 Checkpointing & Crash Recovery `[Doc]`
* **Checkpoint Location:** Configured via `.option("checkpointLocation", "checkpoints/spark_transit_pipeline")`.
* **Recovery Guarantee:** Spark stores Kafka partition offsets and watermark state in its Write-Ahead Log (WAL). If the Spark process is killed during the viva demo and restarted, it resumes from the exact uncommitted offset, and TimescaleDB `ON CONFLICT DO UPDATE` ensures zero duplicate rows.

---

## 3. LightGBM Occupancy Prediction Model

### 3.1 Problem Formulation &Target Definition `[Doc]`
* **Problem Type:** Supervised Regression (`lightgbm.LGBMRegressor`, objective `regression_l1` / `regression`).
* **Objective:** At the moment a bus departs `stop_sequence` $s$ (after boarding and alighting at stop $s$ are completed), predict the **occupancy percentage upon arrival at the upcoming stop $s+1$** (after passenger exchange occurs at stop $s+1$, or approximately $+5\text{ minutes}$ ahead along the corridor).
  * *Clarification on Target:* Since no passengers board or alight while the bus is moving between stop $s$ and stop $s+1$, the physical occupancy *prior* to stop $s+1$'s doors opening is trivially identical to stop $s$'s departure occupancy. Therefore, to make the ML predictor genuinely meaningful, the label $y$ represents the **resulting occupancy % at stop $s+1$** ($O(s+1)\% = \frac{O(s) + B(s+1) - A(s+1)}{C_{\text{total}}} \times 100$).

### 3.2 Feature Set & Leakage Prevention `[Doc]`

| # | Feature Name | Type | Description & Formula |
| :--- | :--- | :--- | :--- |
| 1 | `current_occupancy_pct` | `float` | Bus occupancy % upon departing current stop $s$: $\frac{O(s)}{60} \times 100$. |
| 2 | `current_stop_boarding` | `int` | Passengers who boarded at current stop $s$: $B(s)$. |
| 3 | `current_stop_alighting` | `int` | Passengers who alighted at current stop $s$: $A(s)$. |
| 4 | `headway_sec` | `float` | Seconds elapsed since the previous bus on the same route visited stop $s$. |
| 5 | `hour_of_day` | `int` | Hour ($0\text{--}23$) extracted from `event_timestamp` at stop $s$. |
| 6 | `stop_sequence` | `int` | Ordinal stop index along the route ($1\text{--}14$; stop $15$ is terminal). |
| 7 | `recent_net_flow` | `int` | Net passenger change over the last up-to-3 stops: $\sum_{j=\max(1, s-2)}^{s} (B_j - A_j)$. |
| 8 | `delay_sec` *(Optional)* | `float` | Schedule deviation at stop $s$ (evaluated experimentally). |

* **Exclusion of Lags:** `lag_1_occupancy_pct` and `lag_2_occupancy_pct` are excluded initially because `current_occupancy_pct` plus `recent_net_flow` already capture the Markov state and momentum.
* **Zero Data Leakage Rules:**
  1. Features for stop $s$ never access boarding/alighting or timestamps from stop $s+1$.
  2. Dataset splits are **strictly chronological** by simulation timestamp (never `random_split` / `shuffle=True`).

### 3.3 Offline Training Pipeline & Baseline Evaluation `[Doc]`
1. **Historical Data Generation:** Run the Phase-1 simulator in fast-forward mode for **7 simulated days** ($\approx 40,000$ stop events), process via Spark, pair each stop $s$ ($1 \le s \le 14$) feature vector with the actual occupancy % observed at stop $s+1$ for the same `trip_id`, and save to `data/ml/training_features.parquet`.
2. **Chronological Split:**
   * **Train:** Days 1–5 ($70\%$)
   * **Validation:** Day 6 ($15\%$) — used for early stopping (`early_stopping_rounds=30`).
   * **Test:** Day 7 ($15\%$) — held out for final academic report metrics.
3. **Evaluation Metrics & Persistence Baseline:**
   * Evaluate on Test set using **MAE** (Primary), **RMSE** (Primary), and **$R^2$** (Secondary):
     $$\text{MAE} = \frac{1}{N}\sum_{i=1}^{N} |y_i - \hat{y}_i|, \quad \text{RMSE} = \sqrt{\frac{1}{N}\sum_{i=1}^{N} (y_i - \hat{y}_i)^2}$$
   * **Persistence Baseline:** $\hat{y}_{\text{baseline}}(s+1) = \text{current\_occupancy\_pct}(s)$. The trained LightGBM model (`models/lgbm_occupancy_v1.txt`) must achieve lower MAE and RMSE than the persistence baseline on the Day-7 test split.

### 3.4 Real-Time Streaming Inference `[Doc]`
* On Spark startup, the driver loads `models/lgbm_occupancy_v1.txt` once into memory.
* Inside `foreachBatch`, for every valid `PASSENGER_FLOW` stop event where `stop_sequence < 15`, Spark constructs the 7-feature Pandas DataFrame, invokes `model.predict(X_batch)`, clips predictions to $[0.0, 100.0]$, and emits the prediction record to TimescaleDB (`predictions`) and Kafka (`predictions`).

---

## 4. TimescaleDB Database Design

All time-series tables are converted into TimescaleDB hypertables via `SELECT create_hypertable('table_name', 'time_col', if_not_exists => TRUE);` and enforce **composite unique keys** so replayed micro-batches execute `ON CONFLICT DO UPDATE` safely `[Doc]/[Rec]`.

### 4.1 Schema & Hypertable Definitions (`db/init_schema.sql`)

| Table Name | Type | Partition Column | Unique / PK Constraint (Idempotency) | Key Columns |
| :--- | :--- | :--- | :--- | :--- |
| `gtfs_routes` | Relational | — | `PRIMARY KEY (route_id)` | `route_id`, `route_short_name`, `route_long_name` |
| `gtfs_stops` | Relational | — | `PRIMARY KEY (stop_id)` | `stop_id`, `stop_name`, `stop_lat`, `stop_lon` |
| `gtfs_route_stops` | Relational | — | `PRIMARY KEY (route_id, stop_sequence)` | `route_id`, `stop_id`, `stop_sequence`, `cum_dist_m` |
| `gtfs_shapes` | Relational | — | `PRIMARY KEY (shape_id, shape_pt_seq)` | `shape_id`, `shape_pt_seq`, `lat`, `lon`, `cum_dist_m` |
| `vehicle_telemetry` | Hypertable | `event_timestamp` | `UNIQUE (vehicle_id, event_timestamp)` | `event_id`, `event_timestamp`, `vehicle_id`, `route_id`, `trip_id`, `latitude`, `longitude`, `speed_kmph`, `current_stop_id`, `next_stop_id`, `delay_sec`, `vehicle_status` |
| `passenger_flow` | Hypertable | `event_timestamp` | `UNIQUE (vehicle_id, event_timestamp)` | `event_id`, `event_timestamp`, `vehicle_id`, `route_id`, `stop_id`, `stop_sequence`, `boarding_count`, `alighting_count`, `previous_occupancy`, `current_occupancy`, `total_capacity` |
| `occupancy_state` | Hypertable | `event_timestamp` | `UNIQUE (vehicle_id, event_timestamp)` | `event_timestamp`, `vehicle_id`, `route_id`, `stop_id`, `stop_sequence`, `current_occupancy`, `occupancy_pct`, `crowding_level`, `headway_sec`, `delay_sec` |
| `window_aggregate` | Hypertable | `window_start` | `UNIQUE (route_id, window_start, window_end)` | `window_start`, `window_end`, `route_id`, `avg_occupancy_pct`, `total_boardings`, `total_alightings`, `max_delay_sec` |
| `predictions` | Hypertable | `prediction_time` | `UNIQUE (vehicle_id, prediction_time)` | `prediction_time`, `vehicle_id`, `route_id`, `current_stop_id`, `predicted_next_stop_id`, `predicted_occupancy_pct`, `predicted_crowding_level`, `model_version` |
| `alerts` | Hypertable | `created_at` | `UNIQUE (alert_id)` | `alert_id`, `created_at`, `route_id`, `vehicle_id`, `stop_id`, `alert_type`, `severity`, `occupancy_pct`, `predicted_occupancy_pct`, `message` |

### 4.2 Secondary Indexes for Fast Dashboard & Agent Queries `[Rec]`
* `CREATE INDEX idx_occ_vehicle_time ON occupancy_state (vehicle_id, event_timestamp DESC);` (Fast `DISTINCT ON (vehicle_id)` query for live fleet state).
* `CREATE INDEX idx_pred_route_time ON predictions (route_id, prediction_time DESC);`
* `CREATE INDEX idx_alerts_route_time ON alerts (route_id, created_at DESC);`

---

## 5. Folder Structure & Implementation Sequence

```text
bmtc-transit-intelligence/
├── db/
│   ├── init_schema.sql              # TimescaleDB hypertables, indexes & GTFS reference tables
│   └── db_writer.py                 # psycopg2 execute_values batch UPSERT helper
├── ml/
│   ├── generate_training_data.py    # Builds leakage-free Parquet dataset from simulated runs
│   ├── train_lightgbm.py            # Chronological split, Baseline vs. LightGBM MAE/RMSE/R2, saves model
│   └── models/
│       └── lgbm_occupancy_v1.txt    # Trained LightGBM model artifact
├── streaming/
│   ├── spark_schemas.py             # StructType schemas for Kafka inputs & outputs
│   ├── feature_state.py             # Tracks per-bus headway, recent_net_flow, and occupancy state
│   └── spark_streaming_job.py       # Main Structured Streaming job (Validate, Dedup, Watermark, Predict, Sink)
└── tests/
    └── test_phase3_pipeline.py      # Unit tests for deduplication, leakage-free features, and DB upserts
```

### Step-by-Step Implementation Order
1. **Step 1 — Database Schema (`db/init_schema.sql`, `db/db_writer.py`):** Initialize PostgreSQL/TimescaleDB tables, hypertables, and idempotent `ON CONFLICT` batch insert functions.
2. **Step 2 — Training Dataset & LightGBM Model (`ml/generate_training_data.py`, `ml/train_lightgbm.py`):** Generate 7-day historical stop departures, compute the 7 features + next-stop target, compare Persistence Baseline vs. LightGBM on MAE/RMSE/$R^2$, and export `lgbm_occupancy_v1.txt`.
3. **Step 3 — Spark Schemas & State Manager (`streaming/spark_schemas.py`, `streaming/feature_state.py`):** Define strict PySpark `StructType` definitions and helper logic for `headway_sec` and `recent_net_flow`.
4. **Step 4 — Spark Structured Streaming Job (`streaming/spark_streaming_job.py`):** Wire Kafka sources, quarantine sink, 2-minute watermark, `event_id` deduplication, LightGBM inference inside `foreachBatch`, Alert generation ($\ge 85\%$), and dual sinks (TimescaleDB + Kafka).

---

## 6. Phase 3 Test Cases & Acceptance Criteria

| Test ID | Test Case | Verification Method | Acceptance Criterion |
| :--- | :--- | :--- | :--- |
| **TC-S01** | **Schema Quarantine** | Publish 1 malformed JSON and 1 negative-occupancy event to Kafka. | Spark job continues uninterrupted; both bad records appear in `data/quarantine/invalid_events/`. |
| **TC-S02** | **Watermark & Deduplication** | Publish 100 stop events + 10 exact `event_id` duplicates + 5 late events (60s late). | TimescaleDB `passenger_flow` contains exactly 100 unique rows; late events inside the 2-min watermark are included. |
| **TC-S03** | **ML vs. Baseline Accuracy** | Run `python ml/train_lightgbm.py` on the chronologically split 7-day dataset. | LightGBM achieves lower Test **MAE** and **RMSE** than the Persistence Baseline ($\hat{y} = \text{current\_occupancy\_pct}$) with zero future data leakage. |
| **TC-S04** | **Idempotent Crash Recovery** | Kill `spark_streaming_job.py` mid-run, wait 20s, and restart from checkpoint. | Spark resumes from checkpoint offset; `SELECT COUNT(*)` on `occupancy_state` shows zero duplicate `(vehicle_id, event_timestamp)` records. |
| **TC-S05** | **Overcrowding Alert Trigger** | Inject/simulate a stop event resulting in `current_occupancy_pct >= 85%` or `predicted_occupancy_pct >= 85%`. | A `TRANSIT_ALERT` record is written to TimescaleDB `alerts` and published to Kafka `alerts` within 1 micro-batch ($\le 5\text{ s}$). |

---

## 7. Approved Amendments (2026-11-09)

These come from the planning review against the real Phase 1/2 code and data. Where an amendment conflicts with the text above, the amendment wins. Facts used: `trip_id` is one value per route direction (6 in total), and legs have 36-46 stops (not 15).

### 7.1 Decisions made with the project owner
| # | Decision |
| :--- | :--- |
| D1 | **Spark runs in a Docker container** (local PySpark on Windows needs `winutils.exe`; see Phase 2 PRD B15). This needs a second Kafka listener `INTERNAL://kafka:29092`; the host listener `localhost:9092` stays unchanged. |
| D2 | **Streaming state = `foreachBatch` + a DB-backed cache.** The cache is loaded from TimescaleDB at start-up and updated per batch. Spark's checkpoint holds only Kafka offsets and the deduplication state. |
| D3 | **Prediction horizon = next stop** (about 2-3 minutes ahead). The "+5 minutes" wording is dropped. |
| D4 | **Three crowding levels**: `LOW` (< 50 %), `MODERATE` (50-84 %), `HIGH` (>= 85 %). They match the three map colours. This **replaces the four levels in Phase 1 PRD A2 and the Master PRD (§6, §11)** for everything produced in Phase 3 (`occupancy_state`, `predictions`, `alerts`). The `CRITICAL` tier no longer exists. |

### 7.2 Corrections to this PRD
| # | Was | Now |
| :--- | :--- | :--- |
| C1 | Stops 1-14, "stop 15 is terminal", about 40,000 events | Use each leg's `num_stops` (36-46). Add the feature `stop_fraction` (stop_sequence / num_stops). Real data volume is measured at the start of the training-data milestone. |
| C2 | Pair stop s with s+1 "for the same trip_id" | Pair by `vehicle_id`: sort by time, take the next event, keep it only if `stop_sequence` = s+1 and the direction is the same. `trip_id` is shared by all buses, so it cannot pair rows. |
| C3 | Predict for every stop with `stop_sequence < 15` | Predict only when stop s+1 is **not** the last stop of the leg (the bus empties there, so the answer is trivially 0). Same rule in training and inference. |
| C4 | `gtfs_route_stops` PK `(route_id, stop_sequence)` | PK `(route_id, direction_id, stop_sequence)`. Add `direction_id` to `vehicle_telemetry`, `passenger_flow`, `occupancy_state` and `predictions`. |
| C5 | `alerts` `UNIQUE (alert_id)` | `UNIQUE (alert_id, created_at)`. TimescaleDB requires every unique index to include the partition column. |
| C6 | Timestamps `prediction_time` / `created_at` unspecified | They equal the triggering event's `event_timestamp`, never the wall clock. `alert_id` = hash of (vehicle_id, event_id, alert type). A replayed batch then produces identical rows. |
| C7 | "Checkpoint + foreachBatch = zero duplicates" | `foreachBatch` is **at-least-once**: after a crash the last batch is replayed, and Python variables inside it are lost. TimescaleDB writes are idempotent (`ON CONFLICT`). Kafka outputs can repeat on replay, so they use deterministic keys/IDs and `occupancy-state` is compacted. Claim: at-least-once delivery, effectively-once in the database. |
| C8 | One `checkpointLocation` | One checkpoint folder per streaming query: `checkpoints/<query_name>/`. |
| C9 | `dropDuplicates(["event_id","event_timestamp"])` | `withWatermark` first, then `dropDuplicatesWithinWatermark("event_id")` if available in the installed Spark version (verify; otherwise keep the original form). Events older than the 2-minute watermark are dropped from the stream and counted; the simulator's "very late" defect (150-300 s) falls in this group. The DB unique keys are a second line of defence. |
| C10 | `startingOffsets="latest"` | `earliest` for the first run. After that the checkpoint decides. Old test data is wiped with `docker compose down -v` first. |
| C11 | Default `headway_sec` = 600 | Headway stays missing (NULL/NaN) when no earlier bus is known. Computed per `(route_id, direction_id, stop_id)`. |
| C12 | Features computed separately for training and streaming | One shared function module (`ml/features.py`) is used by both. The model is saved with a metadata file (feature order, version, metrics). |
| C13 | Training data processed "via Spark" | Generated with plain Python from the simulator (fast-forward, fixed seed). Spark is not needed offline. |
| C14 | Persistence baseline only | Add a second baseline: mean occupancy change by (route, direction, stop, hour) from the training days. Report both. The simulated days are statistically identical, so reported metrics describe the synthetic data only. |
| C15 | No JSON schema for the output topics | Strict Pydantic models `OccupancyStateEvent`, `PredictionEvent`, `AlertEvent` (each with `schema_version`), kept in `streaming/output_models.py`. |
| C16 | Quarantine for null / negative values only | Also quarantine: occupancy above capacity, `previous + boarding - alighting` mismatch, `vehicle_id` not matching its pattern, unknown `event_type`. |
| C17 | Alert whenever occupancy >= 85 % | Alert on **crossing**: previous occupancy < 85 % and current >= 85 %, or predicted >= 85 % while current < 85 %. Overcrowding alerts only; delay alerts stay deferred. `window_aggregate` v1 uses `passenger_flow` only (average occupancy, boardings, alightings); `max_delay_sec` from telemetry is an optional follow-up. |

### 7.3 Other rules
- Database passwords come from a gitignored `.env` file (an `.env.example` is committed). Nothing secret goes in code, YAML or the compose file.
- Pipeline settings live in `config/pipeline_config.yaml`, validated with Pydantic like `kafka_config.yaml`.
- Spark integration tests carry the `spark` marker; DB tests carry a new `db` marker. Both are **skipped, not passed**, when their service is down.

### 7.4 Feature module (milestone M2)
| # | Decision |
| :--- | :--- |
| F1 | The tracker and the feature definitions live together in `ml/features.py`. The separate `streaming/feature_state.py` from §5 is dropped: training and Spark both import this one file, and it avoids `ml` importing from `streaming`. |
| F2 | **Feature list** (order = model input order): `current_occupancy_pct`, `current_stop_boarding`, `current_stop_alighting`, `headway_sec`, `hour_of_day`, `stop_sequence`, `recent_net_flow`, `stop_fraction` (8 features: the PRD had 7; `stop_fraction` is added because legs have 36-46 stops, and `stops_remaining` was dropped as redundant). `delay_sec` is not used: passenger events do not carry it. |
| F3 | **Headway** = seconds since the previous *different* bus visited the same (route, direction, stop). Visits are ordered by (time, vehicle_id) so ties are decided the same way on every run. Missing = NaN. |
| F4 | **recent_net_flow** = boarding minus alighting at this stop plus the two stops before it, same bus and direction. An earlier stop counts only if its event is strictly earlier and at most 15 minutes old (guards against mixing in an earlier trip when events are missing). |
| F5 | **Replay safety:** observing a visit again gives the identical row, even when newer visits are already in the state. Guaranteed for visits up to 15 minutes behind the newest one; Spark restores its state by feeding the last few hours of stored visits through the same code. |
| F6 | **Measured data volume** (one simulated day, seed 42): 17,864 passenger events and 16,967 training examples, so 7 days is about 119,000 examples (the PRD's 40,000 was about 3x too low). Simulating a day takes about 11 s. |
| F7 | **Baseline note:** on that day the persistence baseline already has a mean absolute error of about 2.6 percentage points. LightGBM has little room to improve on it, so TC-S03 results must be reported with that context. |

### 7.5 Training and evaluation (milestone M3) - measured 2026-11-09
| # | Decision / result |
| :--- | :--- |
| T1 | **Training table is a CSV, not Parquet** (`data/ml/training_examples.csv`, gitignored, about 15 MB). This avoids the large `pyarrow` dependency. LightGBM's native API is used, so `scikit-learn` is not needed either. Added: `lightgbm==4.7.0`. |
| T2 | **Data:** 7 simulated days, seed 42, run start 08:00, `day` = 24-hour block from the run start. 124,957 passenger events -> **118,873 examples** (about 17,000 per day). Split by day: train days 0-4 (84,954 rows), validation day 5 (17,000), test day 6 (16,919). The script asserts that every train row is earlier than every validation row, and every validation row earlier than every test row. |
| T3 | **Target variants:** "occupancy" (predict the next-stop % directly, as in 3.1) and "delta" (predict the change and add the current % back). Both are trained; the one with the lower *validation* MAE is saved. Validation MAE: occupancy 1.963, delta 1.946, so "delta" was saved. The test day is never used to choose. |
| T4 | **Model files:** `ml/models/lgbm_occupancy_v1.txt` (753 KB) and `lgbm_occupancy_v1.json` (feature order, target variant, seed, data hash, metrics). **Both are committed to git** (small, and the Spark container needs them). `ml/model.py` refuses to load a model whose feature list differs from `ml/features.py`. The prediction is clipped to 0-100. |
| T5 | **TC-S03 PASS (test day).** LightGBM MAE 1.914 / RMSE 2.863 / R2 0.9893. Persistence MAE 2.593 / RMSE 4.431 / R2 0.9745. Profile baseline (average change by route, direction, stop, hour) MAE 2.132 / RMSE 3.241 / R2 0.9863. LightGBM improves MAE by 26 % and RMSE by 35 % over persistence, and by 10 % / 12 % over the profile baseline. Training takes about 5 s; same data + seed gives a byte-identical model. |
| T6 | **How to read this.** Errors are about 2 percentage points (about 1 passenger on a 60-seat bus), because the next stop changes occupancy only a little and part of that change is random (Poisson boarding), which no model can predict. All numbers describe the *simulated* data: days are statistically identical and the model learns the simulator's demand rules (hour, position on the leg, recent flow), not real BMTC behaviour. Feature importance (gain): current occupancy, recent net flow and stop fraction dominate; headway and current alighting matter little. |

### 7.6 Spark in Docker (milestone M4) - measured 2026-11-09
| # | Decision / result |
| :--- | :--- |
| S1 | **Image:** `infra/spark/Dockerfile` = `python:3.12-slim-bookworm` + Java 17 (`openjdk-17-jre-headless`) + `libgomp1` (for LightGBM) + the pinned packages in `infra/spark/requirements.txt` (PySpark 4.3.0, numpy, pydantic, PyYAML, psycopg2-binary, lightgbm). Tagged `bmtc-spark:4.3.0`, about 1.9 GB. A unit test fails if any pin differs from the project's `requirements.txt` / `requirements-spark.txt`. |
| S2 | **No pandas in the image.** PySpark 4.3.0 warns "does not yet fully support pandas >= 3.0.0" and the project uses pandas 3.1.1. The Spark job therefore collects each small micro-batch into plain Python lists (`collect()`), not `toPandas()`. This also keeps the code simpler. |
| S3 | **How it runs:** compose service `spark` with profile `spark` (not started by `docker compose up`). The project folder is mounted at `/app` (no rebuild for code changes); a `spark-ivy` volume mounted at `/root/.ivy2.5.2` (Spark 4.3.0's cache path) keeps the Kafka connector jars, cutting start-up from about 62 s to about 5 s. Environment: `KAFKA_BOOTSTRAP_SERVERS=kafka:29092`, `POSTGRES_HOST=timescaledb`, `POSTGRES_PORT=5432`, password from `.env`. Commands: `docker compose run --rm spark python -m <module>`. |
| S4 | **Kafka change** (Phase 2 PRD B16): second listener `INTERNAL://kafka:29092`; `localhost:9092` unchanged. |
| S5 | **Verified versions:** connector `org.apache.spark:spark-sql-kafka-0-10_2.13:4.3.0` exists on Maven Central; `DataFrame.dropDuplicatesWithinWatermark` exists in PySpark 4.3.0, so amendment C9 uses it. |
| S6 | **Result:** `tools.spark_readiness_check` inside the container read 10 messages from `vehicle-telemetry` over `kafka:29092`: PASS (first key `BMTC_R1_01`, all values valid JSON). This closes TC-K05 (Phase 2 PRD B15). First run 78 s including the one-time connector download. |

### 7.7 Streaming job v1 (milestone M5) - measured 2026-11-09
| # | Decision / result |
| :--- | :--- |
| J1 | **Files:** `streaming/validation.py` (pure Python checks and row mapping), `streaming/spark_schemas.py`, `streaming/spark_streaming_job.py`; settings in `config/pipeline_config.yaml` (`spark:` section). Run: `docker compose run --rm spark python -m streaming.spark_streaming_job` (add `--available-now` to process what is in the topics and stop). |
| J2 | **One validation rule set, not two.** A message is good exactly when the simulator's strict Pydantic models accept it (`PassengerFlowEvent`, `VehicleTelemetryEvent`). This covers every quarantine rule of amendment C16. It runs as a Python UDF, which is fine at this volume (about 6 events per second). |
| J3 | **Quarantine is JSON files, not Parquet** (`data/quarantine/invalid_events/`, gitignored): human-readable, and no `pyarrow` needed. Each record has topic, partition, offset, Kafka timestamp, the reason and the original message. |
| J4 | **Two streaming queries, two checkpoint folders** (`checkpoints/events`, `checkpoints/quarantine`), both reading the same two topics through one source definition. A rejected message never enters the watermark or the deduplication state, so it cannot move the watermark. |
| J5 | **Watermark + `dropDuplicatesWithinWatermark(["event_id"])`** on the event time (the simulator clock), watermark 2 minutes. The micro-batch trigger is 2 seconds; a batch holds at most 5,000 messages. |
| J6 | **Database step:** `foreachBatch` collects each small batch into plain Python lists and writes both tables in ONE transaction through `db_writer.upsert_many` (idempotent). A database error stops the job; the checkpoint lets it resume. |
| J7 | **Spark itself is shown to deduplicate**, not only the database: the job logs how many messages reached the database step, and the tests check that number (100 of 110 published; 1 of 3 in run 2). The database's own unique key would otherwise hide a broken Spark step. |
| J8 | **Results (live, in Docker):** TC-S01 PASS (a broken-JSON message and a negative-occupancy message were quarantined with readable reasons; the 5 good events published around them were all stored; the job did not stop). TC-S02 PASS (110 published, 100 distinct; Spark passed on exactly 100; 5 events 60 s behind the newest were kept; 10 repeats dropped). Extra test PASS: after a first run moved the watermark, a second run on the same checkpoint dropped an event 10 minutes behind it, kept a fresh one, and ignored a repeat of an event from run 1 (so the deduplication state survives a restart). Each test needs about 80 s per job run. |
| J9 | **End-to-end on real data:** the two input topics were reset, the simulator published 0.5 simulated hours with defects on (11,677 messages, 11,129 distinct), and the job stored 10,800 `vehicle_telemetry` rows (30 buses x 360 ticks) + 329 `passenger_flow` rows = 11,129. Nothing lost, and no row duplicated. |
| J10 | **Limits to remember.** (a) In a bulk replay (`--available-now` over old data) the watermark only moves between batches, so "very late" events (150-300 s) were all kept (0 dropped); in live streaming with 2-second batches they would be dropped. (b) After a change to the query plan (as M6 will make), delete `checkpoints/` or Spark refuses to resume. (c) If a topic is deleted and re-created with the same name, delete its checkpoint too. |

### 7.8 Occupancy state and next-stop prediction (milestone M6) - verified 2026-11-09
| # | Decision / result |
| :--- | :--- |
| P1 | **Files:** `streaming/enrichment.py` (features -> model -> crowding level, no Spark inside), `streaming/output_models.py` (the two output messages), `db/gtfs_reference.py` (loads the 4 GTFS tables, answers "next stop"), `db/queries.py` (start-up query). Settings: `crowding` and `prediction` sections of `config/pipeline_config.yaml`. The job gained `--topic-prefix` (read AND write prefixed topics; used by tests). |
| P2 | **Output messages** (amendment C15), strict Pydantic, key `vehicle_id`: `OccupancyStateEvent` (topic `occupancy-state`: stop, occupancy, %, crowding level, headway) and `PredictionEvent` (topic `predictions`: current stop, predicted next stop, predicted %, predicted level, model version). Both carry `source_event_id` (the passenger event that caused them) and use the EVENT time, so a replayed batch gives identical messages. `delay_sec` stays NULL: passenger events do not carry a delay. |
| P3 | **Memory after a restart (decision D2):** headway and recent net flow live in memory on the driver. At start-up the job rebuilds them from the last 2 hours of stored passenger events (`prediction.state_seed_hours`). Testing found that remembering a bus's stops for only 30 minutes made a replay of an older batch give different features, so the memory is now **1 hour**; any visit up to **45 minutes** behind the newest one is replayed with an identical result. A micro-batch holds at most about 14 minutes of events. The model does not need retraining (features only ever use the last 15 minutes). |
| P4 | **Order inside one micro-batch:** (1) enrich, (2) ONE database transaction for raw events + `occupancy_state` + `predictions`, (3) only then publish to Kafka. A crash between 2 and 3 is repaired by the replay: the database upserts change nothing and the Kafka messages are identical. Delivery is therefore at-least-once; `occupancy-state` is compacted by key. |
| P5 | **Kafka output uses Spark's own writer** (Java client: idempotent, murmur2 key hashing, the same as the simulator's partitioning). No new dependency, no image rebuild, no pandas. |
| P6 | **GTFS reference in the database:** 3 routes, 181 stops, 248 route-stop rows, 1,959 shape points (`python -m db.gtfs_reference`, repeatable). The job refuses to start if it is empty. The leg lengths and the next stop of every stop come from this table (one source). |
| P7 | **TC-S06 PASS (end to end, in Docker):** one bus drove 8 stops of the real route 1097. The database holds 8 occupancy states and 8 predictions, the two output topics hold the same 8 + 8 messages, the predicted next stops are the real GTFS stops, and everything equals what the same code computes offline from the same starting memory (exact equality of the messages). |
| P8 | **Also verified:** the earlier tests (TC-S01, TC-S02, the watermark test) still pass with the larger job; same input twice, any batch size, any order inside a batch and a restart seeded from the database all give identical output (unit tests with the real model). |
| P9 | **Not done / limits.** (a) A full pipeline run on a long simulation with a measurement of the live prediction error was NOT done: it needs the demo data, topics and checkpoints to be reset first, which waits for the project owner's OK. The offline test-day result (TC-S03) is the accuracy evidence so far. (b) Alerts and window summaries are the next milestone. (c) After this change `checkpoints/` from the earlier demo run no longer matches the job: delete it before the next real run. |

### 7.9 Alerts and route summaries (milestone M7)
| # | Decision |
| :--- | :--- |
| W1 | **Alert rule (amendment C17), one alert per crossing.** `OVERCROWDING`: the occupancy before the stop was below the high level and after it is at or above it (decided from the event alone: previous = current - boarding + alighting). `PREDICTED_OVERCROWDING`: the model predicts the high level at the next stop while the bus is below it now. A bus that stays full raises nothing more; if it drops and crosses again it alerts again. Severity is always `HIGH`; delay alerts stay deferred. |
| W2 | **Threshold** = `crowding.high_from_pct` (85) from `config/pipeline_config.yaml`, the same number that defines the HIGH label. |
| W3 | **Identity and replay:** `alert_id` = "alert_" + first 16 hex digits of SHA-1("source_event_id\|alert_type"); `created_at` = the event time. A replayed batch therefore produces the identical alert and the table key `(alert_id, created_at)` stops a second row. Message on topic `alerts`, key `route_id` (strict `AlertEvent`, event type `TRANSIT_ALERT`). |
| W4 | **5-minute route summaries are recomputed, not added up, and not a second Spark aggregation (deliberate change to PRD 2.3).** After each batch, in the SAME database transaction as the raw rows, the job recomputes every 5-minute window the batch touched from `passenger_flow` and `vehicle_telemetry` with TimescaleDB `time_bucket` (`db/windows.py`). Reasons: adding up is wrong when Spark replays a batch; late events inside the watermark are picked up for free; Spark would need two chained stateful operators (de-duplication then window), which only run in append mode and publish a window only after it closes plus the watermark. `max_delay_sec` is now filled from the route's telemetry (NULL when none arrived). |
| W5 | **Robustness fix:** an event for a route or stop number that the GTFS reference does not know used to stop the whole job. It is now stored, logged as a warning, not enriched (no state, no prediction), and can still raise a current-occupancy alert. |
| W6 | `db.db_writer.upsert_many` gained `after_write(cursor)`, which runs in the same transaction. If the summary step fails, the raw rows are rolled back too. |
| W7 | **Results (2026-11-10, live in Docker).** Database tests TC-D09 to TC-D12 (9 tests): the windows group correctly, recomputing twice changes nothing, a late event updates its old window, the route's largest delay is reported, and rows and summaries are stored together or not at all: all PASS. **TC-S05 PASS** in two parts. (1) A prepared run of 6 stops of one bus (20, 40, 54, 56, 46, 54 passengers): exactly two OVERCROWDING alerts, at stop 3 and stop 6, none while the bus stayed full at stop 4; the alerts in the database and on the Kafka `alerts` topic equal an offline recomputation; every stored 5-minute window equals a fresh grouping of the stored passenger events. (2) The job running continuously: a bus crossing 85 % produced a stored alert **2.56 s** after the event was published (limit 5 s), and the same alert was on the `alerts` topic keyed by route. The four earlier Spark tests (TC-S01, TC-S02, watermark, TC-S06) still pass with the larger job. |

### 7.10 Crash recovery (milestone M8) - measured 2026-11-10
| # | Decision / result |
| :--- | :--- |
| R1 | **TC-S04 procedure** (`tests/spark/test_crash_recovery.py`, two crash points). Three buses on three different routes (made-up stop ids, so each bus's features depend only on its own events) send 90 events in three groups. The job runs continuously in Docker. Group 2 is published and the container is killed with `docker kill` (SIGKILL: no clean shutdown). After 20 seconds, with the job still down, group 3 is published. The job is restarted on the SAME checkpoint folder. |
| R2 | **Crash point A, "events waiting"** (batch 0 is committed first; then 30 events are published and the job is killed about 1 s later): 30 of 60 events were stored at the kill. After the restart the second run handled 60 messages (the 30 waiting plus the 30 new ones). Nothing lost, nothing duplicated. **PASS.** |
| R3 | **Crash point B, "just after a commit"** (killed the instant the first row of the new batch reached the database; the dangerous moment): all 60 of 60 events were stored when the job died. After the restart the second run handled 60 messages: the 30 new ones plus the 30 it re-read because Spark had not yet recorded that batch as finished. The replay changed nothing in the database, and the Kafka topics held exactly the right messages. **PASS.** |
| R4 | **Checked in both runs:** (1) every published event is in `passenger_flow`, no extra; (2) no duplicate `(vehicle_id, time)` rows in `passenger_flow`, `occupancy_state` and `predictions`, and no duplicate alert; (3) at the moment of the kill the raw table and `occupancy_state` held the same number of rows (one transaction, never half-written); (4) the second run did NOT start from scratch (it handled 60 of the 90 events); (5) states, predictions and alerts equal what the same code gives for the same 90 events with no crash at all; (6) Kafka `occupancy-state`, `predictions` and `alerts` hold 90, 90 and 4 distinct messages, no message missing, and any repeat would have to be byte-identical (none occurred in these runs). |
| R5 | **Limits.** (a) Kafka delivery is at-least-once: a crash after the Kafka publish but before Spark records the batch would send identical copies again (the test allows this and requires identical copies; it did not happen in these runs). (b) Recovery takes about 80 s of wall time in the test (Spark start-up is about 5 s once the connector jars are cached; the rest is the 20 s pause and waiting for batches). (f) The window between the database commit and Spark's own batch commit lasts a few seconds because the Kafka publish sits in it; a crash there replays the whole batch (harmless in the database). The test therefore waits for batch 0's commit file before publishing more, so that it measures the replay of one known batch. (c) The feature memory is rebuilt from the last 2 hours of stored events, so a headway longer than 2 hours is unknown after a restart. (d) A job whose code changes shape cannot reuse an old `checkpoints/` folder. (e) The kill is of the job's container, not of Docker or the computer. |

### Phase 3 acceptance summary (PRD section 6)
| Test | Result | Evidence |
| :--- | :--- | :--- |
| TC-S01 schema quarantine | PASS | broken JSON and negative occupancy quarantined with reasons; the job kept running and stored the 5 good events (§7.7 J8) |
| TC-S02 watermark and de-duplication | PASS | 110 published, Spark passed on exactly 100; 60-second-late events kept; repeats dropped; a 10-minute-late event dropped on a later run (§7.7 J7, J8) |
| TC-S03 model vs baseline | PASS | test day MAE 1.914 vs persistence 2.593, RMSE 2.863 vs 4.431; also beats the stronger profile baseline (§7.5 T5) |
| TC-S04 idempotent crash recovery | PASS | two crash points, nothing lost or duplicated, results equal a run without a crash (§7.10 R2-R4) |
| TC-S05 overcrowding alert | PASS | alert stored 2.56 s after the event (limit 5 s) and published to Kafka; fires on crossing only (§7.9 W7) |
| TC-S06 (added) state and prediction end to end | PASS | database, Kafka and an offline recomputation agree exactly (§7.8 P7) |
| TC-K05 (from Phase 2) Spark reads Kafka | PASS in Docker | host-Windows variant skipped by design (needs winutils) |

### 7.11 Still open (none blocks the next phase)
Delay-alert rules and the `max_delay_sec` window.