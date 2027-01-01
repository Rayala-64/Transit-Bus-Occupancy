# Real-Time Public Transport Occupancy Prediction (BMTC Bengaluru)

## Table of Contents

- [1. Project Overview](#1-project-overview)
- [2. How the System Works](#2-how-the-system-works)
- [3. Technology Stack](#3-technology-stack)
- [4. Prerequisites](#4-prerequisites)
- [5. Installation and Setup](#5-installation-and-setup)
- [6. How to Run the Project](#6-how-to-run-the-project)
- [7. Dashboard User Guide](#7-dashboard-user-guide)
- [8. Key Features](#8-key-features)
- [9. Testing and Validation](#9-testing-and-validation)
- [10. Data Sources, Documentation, and Licensing](#10-data-sources-documentation-and-licensing)

---

## 1. Project Overview

Urban bus commuters often face unpredictable crowding—either waiting for a bus that arrives too full to board or missing a less-crowded bus right behind it—while transit operators lack real-time visibility into sudden demand spikes and vehicle bunching. This project addresses that gap with an end-to-end real-time transit intelligence prototype modeled on Bengaluru Metropolitan Transport Corporation (BMTC) bus routes (`V-335E`, `500-D`, and `V-500CA`). Using real BMTC route geometries and timetables alongside a synthetic passenger and GPS simulator, the system streams live bus telemetry into Apache Kafka, processes and enriches events in Apache Spark Structured Streaming, predicts next-stop occupancy using a LightGBM machine learning model, stores time-series state in TimescaleDB, and serves live maps, overcrowding alerts, and an approval-gated AI assistant through a FastAPI and Next.js web dashboard. This gives commuters immediate clarity on which approaching bus has available seats and enables operators to spot overcrowding early and take informed dispatch decisions.

---

## 2. How the System Works

```
┌─────────────────────────┐      ┌──────────────────────────┐      ┌────────────────────────────────┐
│   BMTC Bus Simulator    │      │   Apache Kafka (KRaft)   │      │  Spark Structured Streaming    │
│  (GTFS + GPS/Passengers)│─────▶│  • vehicle-telemetry     │─────▶│  • Validate & Quarantine       │
│  simulator.controller   │      │  • passenger-flow        │      │  • Deduplicate (event_id)      │
└─────────────────────────┘      └──────────────────────────┘      │  • LightGBM Next-Stop Predict  │
                                              ▲                    │  • Alert Check (>= 85% load)   │
                                              │                    └───────────────┬────────────────┘
                                 ┌────────────┴────────────┐                       │
                                 │   Kafka Output Topics   │◀──────────────────────┤
                                 │  • occupancy-state      │                       ▼
                                 │  • predictions          │       ┌────────────────────────────────┐
                                 │  • alerts               │       │          TimescaleDB           │
                                 └─────────────────────────┘       │  Raw events, states, alerts,   │
                                                                   │  predictions & 5-min summaries │
                                                                   └───────────────┬────────────────┘
                                                                                   │
┌─────────────────────────┐      ┌──────────────────────────┐                      │
│   Next.js Dashboard     │◀────▶│   FastAPI + LangGraph    │◀─────────────────────┘
│  • Commuter & Operator  │ REST │  • WebSocket (/ws/live)  │
│  • Pipeline Monitor     │ & WS │  • Gemini AI Assistant   │
│  • AI Assistant Drawer  │      │  • Kafka Lag & Metrics   │
└─────────────────────────┘      └──────────────────────────┘
```

1. **GTFS Preprocessing & Simulation:** Static BMTC route shapes, stops, and timetables are parsed into reference tables (`simulator/gtfs_loader.py`). The simulator (`simulator/controller.py`) moves 30 synthetic buses (10 per route) along real route lines and generates GPS (`VEHICLE_TELEMETRY`) and stop boarding/alighting (`PASSENGER_FLOW`) events.
2. **Event Streaming (Kafka):** Events are keyed by `vehicle_id` (preserving per-bus order) and published to Kafka topics using an idempotent producer (`simulator/kafka_publisher.py`).
3. **Stream Processing & ML Prediction (Spark + LightGBM):** Every 2 seconds, Spark Structured Streaming (`streaming/spark_streaming_job.py`) validates incoming JSON against strict Pydantic schemas, quarantines malformed records, deduplicates repeated `event_id`s, computes live features (headway, recent net passenger flow), runs LightGBM (`ml/models/lgbm_occupancy_v1.txt`) to predict next-stop occupancy, and raises overcrowding alerts when load reaches `85%`.
4. **Time-Series Storage (TimescaleDB):** Spark commits raw events, current occupancy states, predictions, alerts, and 5-minute route aggregates into TimescaleDB (`db/db_writer.py`) in a single idempotent transaction per micro-batch, then publishes enriched events to Kafka output topics.
5. **Backend API & AI Assistant (FastAPI + LangGraph):** FastAPI (`backend/main.py`) exposes REST endpoints and a 1-second WebSocket live feed (`/ws/live`), monitors Kafka partition lag, and hosts a LangGraph + Google Gemini assistant (`backend/agent/`) that queries live database tools and proposes operator actions for human approval.
6. **Web Dashboard (Next.js):** A browser interface (`frontend/`) provides interactive Leaflet maps, Commuter trip planning, Operator fleet monitoring, live Kafka pipeline diagnostics, and the AI assistant drawer.

---

## 3. Technology Stack

| Category | Technology / Framework | Version | Purpose |
| :--- | :--- | :--- | :--- |
| **Language** | Python | `3.12` | Core backend, simulation, ML, and streaming |
| **Event Streaming** | Apache Kafka (KRaft) | `4.1.1` | Distributed message broker (ZooKeeper-less) |
| **Stream Processing** | Apache Spark (PySpark) | `4.3.0` | Micro-batch validation, deduplication, enrichment | 
| **Machine Learning** | LightGBM | `4.7.0` | Next-stop occupancy regression (`delta` mode)|
| **Time-Series DB** | TimescaleDB (PostgreSQL 17) | `2.30.2-pg17` | Hypertables for telemetry, occupancy, alerts, summaries |
| **Backend API** | FastAPI & Uvicorn | `0.165.0` / `0.54.0` | REST endpoints, WebSocket live updates, health metrics |
| **Agentic AI** | LangGraph & Google Gemini | `1.2.23` / `langchain-google-genai==4.5.1` | Coordinator + Commuter/Operator tool-calling agents|
| **Validation & Data** | Pydantic, NumPy, Pandas, PyYAML | `2.14.3` / `2.5.4` / `3.1.1` / `6.0.3` | Strict event/config schemas and data processing | 
| **Frontend** | Next.js, React, TypeScript | `16.4.6` / `19.3.1` / `5.9.3` | Interactive web dashboard | 
| **Maps & Charts** | Leaflet / react-leaflet, Recharts, Tailwind CSS | `1.9.4` / `5.0.0` / `3.11.0` / `4.3.5` | Live route/bus maps, occupancy & lag charts, styling |
| **Testing** | Pytest & Vitest | `9.2.0` / `5.1.1` | Python unit/integration/Spark/agent & UI unit tests | 

---

## 4. Prerequisites

- **OS:** Windows 10/11 (PowerShell or Git Bash) — Spark runs inside a Linux Docker container so no `winutils.exe` setup is needed.
- **Python:** Python 3.12 installed and available on PATH.
- **Docker Desktop:** Running locally (required for Kafka, TimescaleDB, and the Spark container).
- **Node.js & npm:** Required to run and test the Next.js frontend.
- **BMTC GTFS Feed:** The raw GTFS dataset (~200 MB, not committed to git) placed in `data/gtfs_raw/`.
- **Optional — Google Gemini API Key:** Free key from [Google AI Studio](https://aistudio.google.com/apikey) if you want to use the AI Assistant (all other features work without it).

---

## 5. Installation and Setup

Run all commands from the project root (`Transit Bus Occupancy`).

### 5.1 Python Virtual Environment
```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### 5.2 Environment Variables (`.env`)
Copy `.env.example` to `.env` and set a database password (never commit `.env`):
```powershell
copy .env.example .env
```
Edit `.env` to set `POSTGRES_PASSWORD`. Optionally add `GOOGLE_API_KEY` (and `LLM_MODEL`, default `gemini-3.5-flash-lite`) for the AI assistant.

> **Note:** If you change `POSTGRES_PASSWORD` in `.env` *after* TimescaleDB has already been initialized, run `docker compose down -v` (which wipes existing Kafka and DB volumes) or update the password with `ALTER USER`.

### 5.3 Preprocess GTFS Data
With the GTFS feed extracted into `data/gtfs_raw/`, build the processed route and stop tables in `data/gtfs_processed/`:
```powershell
.venv\Scripts\python -m simulator.gtfs_loader
```

### 5.4 Build Docker Images & Initialize Infrastructure
1. **Start Kafka and TimescaleDB:**
   ```powershell
   docker compose up -d kafka timescaledb
   ```
2. **Create Kafka topics (5 topics, safe to repeat):**
   ```powershell
   .venv\Scripts\python -m infra.kafka.create_topics
   ```
3. **Create database tables and load GTFS reference data (safe to repeat):**
   ```powershell
   .venv\Scripts\python -m db.apply_schema
   .venv\Scripts\python -m db.gtfs_reference
   ```
4. **Build the Spark Docker image (one-time, ~10 minutes, ~1.9 GB):**
   ```powershell
   docker compose build spark
   ```
   *(The first Spark run also downloads the Spark-Kafka Maven connector into a cached Docker volume.)*
5. **Install frontend dependencies (one-time):**
   ```powershell
   cd frontend
   npm install
   cd ..
   ```

*(Note: A pre-trained LightGBM model is already committed in `ml/models/`. You only need to run `ml.generate_training_data` and `ml.train_lightgbm` if you want to reproduce training.)*

---

## 6. How to Run the Project

### Local demo accounts

Open [Log in](http://localhost:3000/login) and choose **Commuter** for the trip planner or **Operator** for the fleet dashboard. Public signup creates Commuters only.

To set up or change a demo login, open a terminal in the project root with Node.js 24 and run the command for the desired role.

```powershell
npm --prefix frontend run demo:account -- operator
npm --prefix frontend run demo:account -- commuter
```

Press Enter to keep the displayed email or type a new one. Enter your new password twice. Input is hidden. Changes take effect immediately and sign out that demo account. The local database in `frontend/.accounts/` is excluded from Git. Run the commands again to provision accounts on another machine.

### Option A: One-Click Demo (Windows)
1. Ensure **Docker Desktop** is running.
2. Double-click [`start_demo.bat`](start_demo.bat) (or run `.\start_demo.bat` in PowerShell).
3. The launcher starts Kafka, TimescaleDB, FastAPI, Next.js, Spark Streaming and the bus simulator. It opens Chrome at `http://localhost:3000`.
4. To stop the demo, run [`stop_demo.bat`](stop_demo.bat). Subsequent launches reuse the real-time data and Spark progress.

**Timing.** Live buses start at the device time and advance at 1×. A two-minute boarding estimate means about two real minutes. Bus locations update every five seconds, with a small processing delay. Event timestamps are stored in UTC. Dashboard times use the browser's time zone. Passenger demand, peak traffic, the model's hour feature and assistant alert times use Bengaluru time (IST).

**Storage.** Accelerated runs can leave future timestamps in the stream. The live stack uses separate Compose volumes (`kafka-realtime` and `timescale-realtime`) and `checkpoints/realtime`. Earlier volumes (`kafka-data` and `timescale-data`) and checkpoints remain separate. Stop old processes before the first live launch.

---

### Option B: Manual Step-by-Step Execution

You will use **5 terminals** (1 setup terminal + 4 long-running service terminals).

#### Terminal 1 — Infrastructure & Initialization
Start Kafka and TimescaleDB, and ensure topics/tables exist:
```powershell
docker compose up -d --wait kafka timescaledb
.venv\Scripts\python -m infra.kafka.create_topics
.venv\Scripts\python -m db.apply_schema
.venv\Scripts\python -m db.gtfs_reference
```
**Verify:** `docker compose ps` shows `bmtc-kafka` and `bmtc-timescaledb` as `healthy`.

#### Terminal 2 — FastAPI Backend
```powershell
.venv\Scripts\python -m uvicorn backend.main:app_factory --factory --port 8000
```
**Expected output:** `Uvicorn running on http://127.0.0.1:8000`. Swagger API docs are available at `http://localhost:8000/docs`.

#### Terminal 3 — Next.js Frontend Dashboard
```powershell
cd frontend
npm run dev
```
**Expected output:** `Ready in ...` on `http://localhost:3000`.

#### Terminal 4 — Spark Structured Streaming
```powershell
docker compose run --rm spark python -m streaming.spark_streaming_job
```
*(For a one-off batch catch-up that stops automatically, add `--available-now`.)*
**Expected output:** Logs showing `model lgbm_occupancy_v1 loaded` followed by periodic batch counts (`batch N: received ... messages, stored ...`).

#### Terminal 5 — Bus Simulator (Producer)
```powershell
.venv\Scripts\python -m simulator.controller --config config\sim_demo.yaml --publish
```
Use `--interactive` for pause, resume, reset and stop. Resume preserves bus positions and resynchronizes the clock. The `--no-wait` flag is restricted to offline `--dry-run` fixtures.
**Expected output:** Warm-up log (`warm-up done: ... 30 buses ready`) followed by live buses appearing on the map within 1–2 minutes.

### Accessing & Stopping Services Safely
- **Dashboard URL:** `http://localhost:3000`
- **API Docs URL:** `http://localhost:8000/docs`
- **Stop manual processes:** Press `Ctrl+C` in Terminals 2–5, then run `docker compose down` to keep the data.

---

## 7. Dashboard User Guide

Open `http://localhost:3000` and use the top header to switch views or open tools:

### Commuter Dashboard (`Commuter` tab)
Designed for daily riders planning a journey. Select a **Route**, your **From** boarding stop, and your **To** destination stop—the app automatically determines the travel direction, highlights your route segment on the Leaflet map, and displays live buses moving along the corridor.

The side panel splits buses into two clear lists: **Coming to your stop** (approaching buses you can catch, ordered nearest first with stop counts and crowding pills: `LOW`, `MODERATE`, `HIGH`) and **Already ahead of you** (buses currently on your stretch). Clicking any bus opens a detail card showing its current load, LightGBM next-stop forecast, speed, and delay.

### Operator Dashboard (`Operator` tab)
Built for transit controllers monitoring network health. At the top, the **Alert Feed** highlights buses that have crossed the `85%` overcrowding threshold (`OVERCROWDING` or `PREDICTED_OVERCROWDING`); clicking an alert selects and focuses that bus on the map.

Below the alerts, the **Fleet List** ranks all active buses from fullest to emptiest with route filter tabs. Selecting a route also displays a **Route Summary** chart of recent 5-minute aggregated load trends, alongside an **Operator Decisions** log recording approved or rejected dispatch actions.

### Pipeline Monitoring (`Pipeline` link → `http://localhost:3000/pipeline`)
Provides live, read-only observability into the Kafka and Spark streaming layer. It lists all five Kafka topics (`vehicle-telemetry`, `passenger-flow`, `occupancy-state`, `predictions`, `alerts`) with per-partition first offsets, newest offsets, messages retained, Spark's last committed checkpoint offset, and current message lag.

Two live charts plot **throughput (messages/second)** and **Spark lag** over time, accompanied by a summary of stored database row counts and quarantined (rejected) malformed events.

### AI Assistant (`AI assistant` button, top right)
Opens a conversational drawer powered by a LangGraph multi-agent workflow and Google Gemini. It automatically adopts the active role (**Commuter** or **Operator**) and answers questions using live database tools—never guessing numbers—while displaying a **"How I got this answer"** tool trace and flagging any ungrounded figures.

In **Operator** mode, if you ask the assistant to dispatch a reserve bus, hold a bus, or short-turn a trip, it pauses at a human-in-the-loop **Approval Card**. Nothing is recorded until you click **Approve** or **Reject**, which logs the simulated decision to the `operator_actions` audit table.

---

## 8. Key Features

- **Real BMTC Route Modeling:** Uses actual GTFS stop sequences, route shapes, and timetable-calibrated leg speeds for routes `V-335E`, `500-D`, and `V-500CA`.
- **Realistic Defect Injection:** Simulator `--defects` mode injects duplicate `event_id`s and late-arriving events to test stream reliability end-to-end.
- **Fault-Tolerant Kafka Streaming:** Single-node KRaft broker with `murmur2_random` key partitioning by `vehicle_id`, idempotent producers (`acks=all`), and controlled topic creation.
- **Zero Train/Serve Skew:** Training (`ml/train_lightgbm.py`) and live Spark streaming (`streaming/enrichment.py`) import the exact same feature computation (`ml/features.py`) and schema validation (`simulator/models/events.py`).
- **Idempotent Database & Crash Recovery:** Spark checkpoints and PostgreSQL `ON CONFLICT DO UPDATE` transactions ensure crash replays neither lose nor duplicate records.
- **Live WebSocket Updates & Human-in-the-Loop AI:** 1-second live fleet snapshots over `/ws/live` and an approval-gated LangGraph assistant.

---

## 9. Testing and Validation

### Automated Test Suites
```powershell
.venv\Scripts\python -m pytest -q                    # Full suite (skips DB/Kafka/LLM if services are stopped)
.venv\Scripts\python -m pytest -q -m kafka           # Kafka broker tests (requires running Kafka)
.venv\Scripts\python -m pytest -q -m db              # TimescaleDB tests (requires running TimescaleDB + .env)
.venv\Scripts\python -m pytest -q -m api             # FastAPI endpoint & WebSocket tests (requires TimescaleDB)
.venv\Scripts\python -m pytest -q -m agent           # LangGraph agent tests (scripted model, no API key needed)
.venv\Scripts\python -m pytest -q -m "not spark"     # Everything except slow Docker Spark tests (~1.5 min)
.venv\Scripts\python -m pytest -q tests/spark        # End-to-end Spark + DB + Kafka tests (~5.5 min)
.venv\Scripts\python -m pytest -q -m llm -s tests/agent/test_live_gemini.py  # Live Gemini check (needs GOOGLE_API_KEY)
```
Frontend tests:
```powershell
cd frontend
npm test
```

### Manual Infrastructure & CLI Checks
- **Inspect Kafka topics and partition details:**
  ```powershell
  docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --describe
  ```
- **Inspect Kafka consumer group offsets (e.g., demo group):**
  ```powershell
  docker compose exec kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group spark-occupancy-demo
  ```
- **Verify Spark-to-Kafka connectivity (via Docker):**
  ```powershell
  docker compose run --rm spark python -m tools.spark_readiness_check
  ```
- **Inspect TimescaleDB tables and row counts:**
  ```powershell
  docker compose exec timescaledb psql -U bmtc -d bmtc -c "\dt"
  docker compose exec timescaledb psql -U bmtc -d bmtc -c "SELECT 'vehicle_telemetry' AS tbl, COUNT(*) FROM vehicle_telemetry UNION ALL SELECT 'passenger_flow', COUNT(*) FROM passenger_flow UNION ALL SELECT 'occupancy_state', COUNT(*) FROM occupancy_state UNION ALL SELECT 'predictions', COUNT(*) FROM predictions UNION ALL SELECT 'alerts', COUNT(*) FROM alerts;"
  ```

---

## 10. Data Sources, Documentation, and Licensing

- **GTFS Feed Attribution:** Route geometries, stops, and timetables originate from the unofficial community GTFS feed [Vonter/bmtc-gtfs](https://github.com/Vonter/bmtc-gtfs) (derived from the Namma BMTC app), licensed under **ODbL 1.0**. Please credit it in any report or derivative work.
- **Synthetic Data Disclaimer:** Vehicle speeds, passenger demand rates, dwell times, delays, and operator action executions are **synthetic simulation parameters**, not measured live BMTC operational data.
- **Project Documentation:**
  - [Project Rules (`CLAUDE.md`)](CLAUDE.md)
  - [Master PRD](docs/master_prd_transit_occupancy_agentic_intelligence.md)
  - [Phase 1 PRD (GTFS & Simulation)](docs/phase_1_prd_gtfs_simulation.md)
  - [Phase 2 PRD (Kafka Streaming)](docs/phase_2_prd_apache_kafka_event_streaming.md)
  - [Phase 3 PRD (Spark, LightGBM & TimescaleDB)](docs/phase_3_prd_spark_streaming_lightgbm_timescaledb.md)
  - [Phase 4 PRD (FastAPI & Next.js Dashboard)](docs/phase_4_prd_fastapi_langgraph_agent_next_js_dashboard.md)
  - [Phase 5 PRD (Bus-Pulse AI Assistant)](docs/phase_5_prd_bus_pulse_agentic_ai_mvp.md)
  - [Development Status](docs/development/development_status.md)
