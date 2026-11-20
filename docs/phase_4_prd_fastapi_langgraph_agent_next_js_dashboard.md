# PHASE 4 PRD: FastAPI Backend, LangGraph Agentic AI & Next.js Dashboard

**Project:** Real-Time Public Transport Occupancy Prediction & Agentic Transit Intelligence  
**Academic Alignment:** `AI373TA` (Agentic Artificial Intelligence — Units II, III, IV: Tool calling, LangGraph workflows, Coordinator-Worker-Delegator (CWD) pattern, and memory management) & `AI372IA` (Real-time visualization).

> **Legend:** `[Doc]` = Derived from Phase-1 slides, Master PRD, & `AI373TA` syllabus | `[Rec]` = Architectural recommendation for a lightweight, demonstrable prototype.

---

## 1. Phase 4 System Architecture & Data Flow

```text
                       [TimescaleDB Hypertables & GTFS Tables]
                                  ▲               │
             (Verified SQL Tools) │               │ (Async REST & Polling)
                                  │               ▼
┌─────────────────────────────────┴─────────────────────────────────────────┐
│                         FastAPI Backend Server                            │
│  • REST API Router (/api/routes, /api/fleet/live, /api/analytics, etc.)   │
│  • WebSocket Manager (/ws/live) ◄── [Kafka Consumer Group: fastapi-live]  │
│  • LangGraph CWD Agent Engine (/api/agent/chat)                           │
│    [Coordinator] ──► [Fleet Analytics Worker] / [Operations Alert Worker] │
└───────────────────┬───────────────────────────────────┬───────────────────┘
                    │ (JSON REST + Tool Traces)         │ (2s Live Push)
                    ▼                                   ▼
┌───────────────────────────────────────────────────────────────────────────┐
│                 Next.js + TypeScript + Tailwind Frontend                  │
│  • Leaflet Map (BMTC Polylines, Stops, Color-Coded Moving Bus Markers)    │
│  • Analytics Panel (Current vs. LightGBM Predicted Occupancy Charts)      │
│  • Live Alert Ticker & Kafka Consumer Lag / Simulator Control Bar         │
│  • Agentic AI Chat Drawer (Natural Language Q&A + Visible Tool Call Log)  │
└───────────────────────────────────────────────────────────────────────────┘
```

* **Strict Architectural Boundary `[Doc]`:** The Next.js frontend never connects directly to Kafka or TimescaleDB. All live state, predictions, and AI responses flow through FastAPI.

---

## 2. FastAPI Backend & WebSocket Specification

### 2.1 REST API Endpoints (`backend/api/routes.py`) `[Rec]`

| Method & Path | Purpose | Backing Query / Source | Response Payload Summary |
| :--- | :--- | :--- | :--- |
| `GET /api/routes` | Load static BMTC network on map init. | `gtfs_routes`, `gtfs_route_stops`, `gtfs_shapes` | List of 3 routes with ordered 15 stops and `[[lat, lon], ...]` polyline arrays. |
| `GET /api/fleet/live` | Snapshot of all 30 buses. | `DISTINCT ON (vehicle_id)` from `vehicle_telemetry` JOIN `occupancy_state` | Latest GPS, speed, delay, `current_occupancy`, `occupancy_pct`, and `crowding_level`. |
| `GET /api/vehicles/{vehicle_id}` | Detailed drill-down for a selected bus. | `occupancy_state` + `predictions` (last 15 stops) | Historical stop occupancy trace + upcoming stop LightGBM prediction. |
| `GET /api/routes/{route_id}/analytics` | Route-level crowding trends. | `window_aggregate` + `predictions` | 5-min windowed boarding/alighting totals, average occupancy %, and stop forecasts. |
| `GET /api/alerts` | Active overcrowding & delay alerts. | `alerts` (`ORDER BY created_at DESC LIMIT 50`) | Alert list (`OVERCROWDING_THRESHOLD`, `HIGH_DELAY`) with severity and message. |
| `GET /api/system/metrics` | Viva demo pipeline telemetry. | Kafka Admin/Consumer client + DB counts | Partition offset counts, consumer lag per partition (`P0, P1, P2`), quarantine count. |
| `POST /api/agent/chat` | Conversational Agentic AI endpoint. | LangGraph CWD Workflow | `{"reply": "...", "active_worker": "...", "tool_calls": [...], "thread_id": "..."}` |

### 2.2 Real-Time WebSocket Bridge (`WS /ws/live`) `[Doc]/[Rec]`
* **Mechanism:** FastAPI runs a background async task consuming Kafka downstream topics (`occupancy-state`, `predictions`, `alerts`) under `group.id="fastapi-live"` (with a 2-second TimescaleDB fallback poller so the UI works smoothly even if restarted mid-demo).
* **Broadcast Payload:** Pushes delta frames (`{"type": "FLEET_UPDATE" | "NEW_ALERT" | "PREDICTION_UPDATE", "data": ...}`) to all connected Next.js clients.

---

## 3. Agentic AI Specification (LangGraph CWD Architecture)

To directly satisfy the **`AI373TA` Agentic AI syllabus (Units II, III, IV)**, the assistant is engineered as a multi-node **Coordinator-Worker-Delegator (CWD)** state graph using `langgraph` `[Doc]`.

### 3.1 Core Guardrails `[Doc]`
1. **Zero LLM Arithmetic:** The LLM is strictly forbidden from guessing or calculating bus occupancy, headway, or predictions. All numbers must come from deterministic Python/SQL tools querying TimescaleDB.
2. **Grounded Answers Only:** If a user asks about a non-existent route or bus, the tool returns an empty result and the agent explicitly states only the 3 active BMTC routes are monitored.

### 3.2 LangGraph CWD State & Node Design (`backend/agent/graph.py`) `[Doc]/[Rec]`

```text
[User Query + thread_id]
           │
           ▼
┌──────────────────────┐
│   Coordinator Node   │ (Classifies intent & delegates to Worker)
└──────────┬───────────┘
           ├──────────────────────────────┐
           ▼                              ▼
┌─────────────────────────┐    ┌─────────────────────────┐
│ Fleet Analytics Worker  │    │ Operations Alert Worker │
│ (Telemetry & ML Tools)  │    │ (Crowding & Dispatch)   │
└──────────┬──────────────┘    └──────────┬──────────────┘
           ▼                              ▼
   [ToolNode Execution]           [ToolNode Execution]
   (TimescaleDB Queries)          (Alerts & Rules Engine)
           └──────────────┬───────────────┘
                          ▼
               ┌──────────────────────┐
               │   Synthesizer Node   │ (Formats grounded response + tool trace)
               └──────────────────────┘
```

* **Agent State Schema (`TypedDict`):** `messages` (chat history), `next_worker` (`fleet_worker` | `ops_worker` | `FINISH`), `tool_traces` (list of executed SQL/Python tool names and outputs for UI display).
* **Memory Architecture (`AI373TA` Unit-IV):**
  * **Short-Term Working Memory:** LangGraph `MemorySaver` checkpointer keyed by `thread_id` so follow-up questions (e.g., *"What about its next stop?"*) resolve context automatically.
  * **Long-Term Knowledge Base:** Read-only access to TimescaleDB historical hypertables and static BMTC operational policies.

### 3.3 Deterministic Agent Tools (`backend/agent/tools.py`) `[Doc]/[Rec]`

| Tool Name | Assigned Worker | Input Arguments | Deterministic SQL / Logic Executed |
| :--- | :--- | :--- | :--- |
| `get_live_bus_status` | Fleet Analytics | `vehicle_id: str` (or `route_id: str`) | Queries latest `occupancy_state` & `vehicle_telemetry` row for exact occupancy %, stop, speed, and delay. |
| `get_next_stop_prediction` | Fleet Analytics | `vehicle_id: str` | Queries `predictions` table for the latest LightGBM predicted occupancy % at the upcoming stop. |
| `get_route_crowding_summary` | Fleet Analytics | `route_id: str` | Queries `window_aggregate` for recent boarding/alighting totals, peak stops, and average route load. |
| `get_active_transit_alerts` | Operations Alert | `route_id: Optional[str]` | Fetches recent `CRITICAL` ($\ge 85\%$) overcrowding and delay alerts from `alerts`. |
| `recommend_dispatch_action` | Operations Alert | `route_id: str` | Deterministic rule evaluator: checks if $\ge 2$ consecutive buses on `route_id` exceed $85\%$ predicted occupancy or headway $> 900\text{ s}$, returning structured dispatch/short-turn recommendations for the LLM to explain. |

---

## 4. Next.js + Leaflet Frontend Specification

Built with **Next.js (App Router), TypeScript, Tailwind CSS, Recharts, and React-Leaflet** (`ssr: false` for Leaflet canvas rendering) `[Doc]/[Rec]`.

### 4.1 Four Core UI Modules
1. **Interactive Bengaluru Transit Map (`components/TransitMap.tsx`):**
   * Renders OpenStreetMap tiles centered on Bengaluru (`12.9716, 77.5946`).
   * Draws distinct colored GTFS polylines for the 3 selected BMTC routes and stop circles for all 45 stops.
   * Renders live moving bus markers color-coded by `crowding_level`:
     * **Green (`LOW`):** $< 50\%$
     * **Amber (`MODERATE` / `HIGH`):** $50\% \text{--} 84\%$
     * **Red (`CRITICAL`):** $\ge 85\%$ (with pulsing ring animation).
2. **Fleet & Prediction Analytics Panel (`components/AnalyticsPanel.tsx`):**
   * **Route Filter Tabs:** Switch between `All Routes`, `Route 1`, `Route 2`, `Route 3`.
   * **Bus Inspector Card:** Clicking any bus marker shows `vehicle_id`, current stop $\rightarrow$ next stop, seated vs. standing split, current occupancy %, and **LightGBM Predicted Next-Stop Occupancy %**.
   * **Stop-Level Comparison Chart:** Bar/line chart comparing current occupancy vs. predicted occupancy across upcoming stops.
3. **Live Alert Feed & Kafka Pipeline Status Bar (`components/AlertTicker.tsx`):**
   * Top status strip showing live WebSocket connection status, active buses (`30/30`), and Kafka partition lag (`P0, P1, P2`) for viva demonstration.
   * Scrolling feed of `OVERCROWDING_THRESHOLD` ($\ge 85\%$) and delay alerts.
4. **Agentic AI Transit Copilot Drawer (`components/AgentChatDrawer.tsx`):**
   * Slide-out chat interface with quick-prompt chips (e.g., *"Which buses on Route 335E are predicted to overcrowd?"*, *"Recommend dispatch actions for active alerts"*).
   * **Expandable "Agent Reasoning & Tool Trace" Accordion:** Displays `[Coordinator -> Ops Worker] -> Called: get_active_transit_alerts()` so examiners can verify the CWD architecture and deterministic tool usage live.

---

## 5. Folder Structure & Implementation Sequence

```text
bmtc-transit-intelligence/
├── backend/
│   ├── main.py                      # FastAPI app entry, CORS, lifespan Kafka/DB poller
│   ├── db_client.py                 # Async/Sync TimescaleDB connection pool & queries
│   ├── ws_manager.py                # WebSocket connection manager & live broadcast loop
│   ├── api/
│   │   └── routes.py                # REST endpoints (/routes, /fleet/live, /analytics, /alerts)
│   └── agent/
│       ├── tools.py                 # 5 deterministic @tool functions querying TimescaleDB
│       ├── prompts.py               # CWD system prompts (Coordinator, Fleet Worker, Ops Worker)
│       └── graph.py                 # LangGraph StateGraph (CWD nodes, edges, MemorySaver)
├── frontend/
│   ├── package.json
│   ├── src/
│   │   ├── app/
│   │   │   ├── layout.tsx
│   │   │   └── page.tsx             # Main dashboard grid layout
│   │   ├── components/
│   │   │   ├── TransitMap.tsx       # Leaflet map, polylines, stops, live bus markers
│   │   │   ├── AnalyticsPanel.tsx   # Bus inspector, LightGBM prediction cards & Recharts
│   │   │   ├── AlertTicker.tsx      # Real-time crowding alerts & Kafka partition status
│   │   │   └── AgentChatDrawer.tsx  # LangGraph chat UI with visible CWD tool-call badges
│   │   └── types/
│   │       └── transit.ts           # TypeScript interfaces matching Phase 1–3 schemas
└── tests/
    └── test_phase4_api_agent.py     # Integration tests for REST, WebSockets, and LangGraph tools
```

### Step-by-Step Implementation Order
1. **Step 1 — FastAPI Data Layer & REST Endpoints (`backend/db_client.py`, `backend/api/routes.py`):** Implement TimescaleDB read queries for GTFS geometry, live fleet state, predictions, and alerts.
2. **Step 2 — WebSocket Live Bridge (`backend/ws_manager.py`, `backend/main.py`):** Stream real-time bus movements, predictions, and alerts to connected clients.
3. **Step 3 — LangGraph CWD Agent (`backend/agent/tools.py`, `backend/agent/graph.py`):** Build the 5 SQL-backed tools and wire the Coordinator $\rightarrow$ Worker $\rightarrow$ Synthesizer `StateGraph` with `MemorySaver`.
4. **Step 4 — Next.js + Leaflet Dashboard (`frontend/`):** Build the map component, prediction charts, alert ticker, and AI chat drawer with tool-trace badges.

---

## 6. Phase 4 Test Cases & Acceptance Criteria

| Test ID | Test Case | Verification Method | Acceptance Criterion |
| :--- | :--- | :--- | :--- |
| **TC-U01** | **Map Geometry & Live Markers** | Open Next.js dashboard while simulator & Spark run. | All 3 BMTC route polylines, 45 stops, and 30 moving bus markers render accurately on road shapes without off-road jumps. |
| **TC-U02** | **Real-Time WebSocket Latency** | Observe browser Network $\rightarrow$ WS tab during simulation ticks. | Bus coordinates, occupancy %, LightGBM predictions, and $\ge 85\%$ alerts update on the UI within $\le 3\text{ seconds}$ of event generation. |
| **TC-A01** | **Deterministic Tool Grounding** | Ask Agent: *"What is the current and predicted occupancy of bus BMTC_R1_01?"* | Response JSON shows `Fleet Analytics Worker` invoked `get_live_bus_status` and `get_next_stop_prediction`, and numbers match TimescaleDB `100%`. |
| **TC-A02** | **CWD Routing & Decision Support** | Ask Agent: *"Are there any overcrowding alerts right now, and what action should operations take?"* | `Coordinator` routes to `Operations Alert Worker`, invokes `get_active_transit_alerts` + `recommend_dispatch_action`, and returns an actionable dispatch plan. |
| **TC-A03** | **Conversational Memory (`MemorySaver`)** | Ask: *"Check bus BMTC_R2_03."* Follow up with: *"What is its predicted occupancy at the next stop?"* | Using the same `thread_id`, the agent resolves *"its"* to `BMTC_R2_03` without asking the user to repeat the bus ID. |
---

## 7. Amendments (approved plan 2026-11-19)

**Scope change:** Phase 4 builds the FastAPI REST API, the WebSocket and the Next.js + Leaflet dashboard. The LangGraph agent (sections 3, 4.1 module 4 and TC-A01 to TC-A03) moves to Phase 5 (`phase_5_prd_bus_pulse_agentic_ai_mvp.md`). Phase 4 ships only a disabled AI Copilot drawer and `POST /api/agent/chat` returning 501. A simple From/To trip picker is added to the fleet map.

| # | The PRD said | The real system | Decision |
| :--- | :--- | :--- | :--- |
| A1 | 15 stops per route, 45 stops | Legs have 36 to 46 stops (R1 46/43, R2 36/36, R3 44/43); 181 distinct stops | Draw every stop of the selected leg. |
| A2 | One polyline per route | Two per route (one per direction); shape ids are spelt inconsistently (`V-335E UP` / `335-E DOWN`) | New table `gtfs_route_shapes` (route, direction, shape_id, headsign) loaded from `trips.csv`. Never build the shape name from a string. |
| A3 | `CRITICAL` at 85 % or more; alert types `OVERCROWDING_THRESHOLD`, `HIGH_DELAY` | Levels are LOW, MODERATE, HIGH; alert types `OVERCROWDING`, `PREDICTED_OVERCROWDING`; no delay alerts | Red means HIGH. No delay alerts in the UI. |
| A4 | Seated and standing split | Not stored in the database | Show occupancy, capacity (60) and percent only. |
| A5 | Delay from `occupancy_state` | That column is always empty | Take delay from `vehicle_telemetry`. |
| A6 | Kafka consumer feeds the WebSocket | Bus GPS is in no output topic | One database poller (about 1 s). Kafka is used only for consumer lag in the status bar. |
| A7 | `/api/system/metrics` includes the quarantine count | Quarantine is JSON files in `data/quarantine` | Count those files read-only. |
| A8 | `POST /api/agent/chat` works | Agent is Phase 5 | Returns 501 "AI copilot arrives in Phase 5". |
| A9 | Test ids TC-U01 to U02 | Plan adds API and UI checks | New ids TC-API-01..06 and TC-U01..U06 are defined in the approved plan; the PRD's TC-U01/U02 are covered by them. |

**Time note:** every timestamp in the database is the simulator's clock, not the wall clock. Queries are anchored on the newest event (`MAX(event_timestamp)`), never on `now()`.
