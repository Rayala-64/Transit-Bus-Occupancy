# PHASE 5 PRD: Bus-Pulse Agentic AI MVP & Implementation Roadmap

**Project:** Real-Time Public Transport Occupancy Prediction & Agentic Transit Intelligence  
**Academic Alignment:** `AI373TA` (Agentic Artificial Intelligence — Units I–IV: Perception, Planning, Tool Calling, Coordinator-Worker-Delegator (CWD), Memory, and Human-in-the-Loop).

> **Legend:** `[Doc]` = Derived from finalized Bus-Pulse MVP architecture & `AI373TA` syllabus | `[Rec]` = Implementation recommendation for a lightweight, demonstrable prototype.

---

## 1. Overview & Architectural Philosophy

The **Bus-Pulse Agentic AI MVP** provides a dual-persona conversational intelligence layer over real-time BMTC transit streams stored in **TimescaleDB** `[Doc]`. Rather than over-complicating the graph with a standalone Insight Agent node, analytical intelligence is implemented as a **Shared Insight Tool Library** accessible by two specialist workers under a unified **Coordinator + Delegator** `[Doc]`:

1. **Coordinator + Delegator:** Classifies user intent (`COMMUTER` vs. `OPERATOR`), delegates via conditional LangGraph edges, and synthesizes grounded responses `[Doc]`.
2. **Commuter Assistant (Passenger Specialist):** Helps passengers discover routes, compare incoming buses, check live/predicted crowding, and choose comfortable travel options `[Doc]`.
3. **Operator Intelligence (Transit Control Specialist):** Combines crowd/delay diagnostics with capacity advisory. Explains root causes of bottlenecks and proposes fleet actions (e.g., reserve bus dispatch, headway regulation) gated behind **Human-in-the-Loop (HITL)** administrator approval `[Doc]`.

---

## 2. Core Agentic AI Principles (`AI373TA` Alignment)

| Agentic Concept | Bus-Pulse Implementation `[Doc]/[Rec]` |
| :--- | :--- |
| **Perception** | Observing real-time environment state via structured FastAPI/TimescaleDB snapshots (bus GPS, current occupancy, LightGBM predictions, headway gaps, and active alerts). |
| **Planning & Decision-Making** | Breaking a query into sequence steps (e.g., *Fetch route crowding $\rightarrow$ Check headway gap $\rightarrow$ Formulate capacity intervention*). |
| **Tool Calling** | Deterministic Python `@tool` functions backed by FastAPI services and read-only SQL queries. **Zero LLM arithmetic** is permitted. |
| **CWD Multi-Agent Pattern** | **Coordinator-Worker-Delegator** topology where the Coordinator routes to specialized Worker nodes (`Commuter Assistant` or `Operator Intelligence`). |
| **Human-in-the-Loop (HITL)** | LangGraph `interrupt_before=["execute_fleet_action"]` pauses execution when Operator Intelligence recommends a fleet intervention until the administrator clicks **Approve** or **Reject** on the UI. |

---

## 3. LangGraph Topology & Shared State Design

```text
                       [User Query + Persona / Context]
                                      │
                                      ▼
                     ┌─────────────────────────────────┐
                     │     Coordinator + Delegator     │
                     │ (Intent Classification & Route) │
                     └────────────────┬────────────────┘
                                      │ (Conditional Edge)
                    ┌─────────────────┴─────────────────┐
                    ▼                                   ▼
     ┌─────────────────────────────┐     ┌─────────────────────────────┐
     │     Commuter Assistant      │     │    Operator Intelligence    │
     │   (Passenger Specialist)    │     │ (Insight + Capacity Advisor)│
     └──────────────┬──────────────┘     └──────────────┬──────────────┘
                    │                                   │
                    └─────────────────┬─────────────────┘
                                      ▼
                     ┌─────────────────────────────────┐
                     │   Shared Insight Tool Library   │
                     │ (Read-Only FastAPI / DB Tools)  │
                     └────────────────┬────────────────┘
                                      │
                 ┌────────────────────┴────────────────────┐
                 │ (Read-Only Query)                       │ (If Operational Command Proposed)
                 ▼                                         ▼
  ┌─────────────────────────────┐           ┌─────────────────────────────┐
  │    Coordinator Synthesis    │           │   HITL Approval Interrupt   │
  │  (Grounded Final Response)  │           │ (Admin Approve / Reject UI) │
  └─────────────────────────────┘           └──────────────┬──────────────┘
                                                           ▼
                                            ┌─────────────────────────────┐
                                            │  Simulated Action Executor  │
                                            └─────────────────────────────┘
```

### Shared LangGraph State Schema (`BusPulseAgentState`) `[Doc]/[Rec]`

```python
class BusPulseAgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]  # Conversational history
    user_role: Literal["commuter", "operator", "auto"]   # Selected UI mode or auto-detected
    delegated_to: Literal["commuter_agent", "operator_agent", "synthesizer"]
    tool_traces: list[dict]                              # Log of called tools & raw outputs for UI transparency
    pending_action: Optional[dict]                       # Populated when Operator proposes a fleet command
    approval_status: Optional[Literal["PENDING", "APPROVED", "REJECTED"]]
```

---

## 4. Agent Roles & Responsibilities

### 4.1 Coordinator + Delegator (`agent/coordinator.py`) `[Doc]`
* **Entry Role:** Inspects the incoming user message and UI persona toggle.
* **Simple Conditional Routing:**
  * Queries about taking a bus, stop arrival times, crowding comparison between next two buses, or route corridors $\rightarrow$ routes to `commuter_agent`.
  * Queries about fleet bottlenecks, overcrowding alerts ($\ge 85\%$), bunching/headway gaps, delay trends, or dispatching extra buses $\rightarrow$ routes to `operator_agent`.
* **Exit Role (Synthesizer):** Consolidates tool outputs into a clear, user-friendly response with explicit data citations (e.g., `BMTC_R1_01`, `86.7% occupancy`).

### 4.2 Commuter Assistant (`agent/commuter_agent.py`) `[Doc]`
* **Target User:** Daily BMTC bus passengers.
* **Capabilities:**
  * **Route & Corridor Discovery:** Identifies which of the 3 monitored BMTC routes connects origin and destination stops.
  * **Alternative Bus Comparison:** Compares the immediate next bus vs. the following bus at a stop using current occupancy, LightGBM predicted arrival occupancy, and ETA/headway.
  * **Journey Recommendation:** Advises whether to board now or wait (e.g., *"Bus BMTC_R1_01 arrives in 2 mins but is predicted to be at 91% CRITICAL occupancy. Waiting 7 mins for BMTC_R1_02 gives you a projected 48% MODERATE load with available seating"*).

### 4.3 Operator Intelligence (`agent/operator_agent.py`) `[Doc]`
* **Target User:** BMTC transit controllers and depot managers.
* **Capabilities:**
  * **Combined Insight & Capacity Advisory:** Analyzes route-wide occupancy distributions, LightGBM short-horizon surge predictions, bus bunching (`headway_sec < 180`), and large headway gaps (`headway_sec > 900`).
  * **Root-Cause Explanation:** Explains *why* an alert triggered (e.g., *"Evening peak boarding surge at Domlur + 14-minute headway gap caused BMTC_R1_01 to breach 88% capacity"*).
  * **Intervention Proposal (HITL Gated):** Proposes concrete actions (`DISPATCH_RESERVE_BUS`, `HOLD_AT_STOP_FOR_HEADWAY`, `SHORT_TURN_BUS`) via `propose_fleet_intervention`, pausing the graph for administrator confirmation.

---

## 5. Shared Insight Tool Library (`agent/tools.py`)

All tools invoke controlled FastAPI service functions querying **TimescaleDB**. Analytical tools are strictly **read-only** `[Doc]`.

| Tool Name | Access Mode | Used By | Purpose & Returned Data |
| :--- | :--- | :--- | :--- |
| `get_route_corridor_info` | Read-Only | Both | Returns ordered stops, total distance, and active vehicles for a `route_id` or origin-destination stop pair. |
| `compare_upcoming_buses_at_stop` | Read-Only | Commuter / Operator | For a given `stop_id` and `route_id`, returns the next 2–3 approaching buses, their distance/ETA, current occupancy %, and LightGBM predicted occupancy %. |
| `analyze_occupancy_and_predictions` | Read-Only | Both (Shared Insight) | Returns current vs. +5 min LightGBM predicted occupancy, seated/standing split, and crowding tier (`LOW`, `MODERATE`, `HIGH`, `CRITICAL`) for a bus or route. |
| `analyze_headway_and_delays` | Read-Only | Both (Shared Insight) | Computes inter-bus headway gaps (`headway_sec`), flags bus bunching or service gaps, and reports schedule `delay_sec` across a route. |
| `get_active_operational_alerts` | Read-Only | Operator | Fetches active overcrowding ($\ge 85\%$) and delay alerts from the `alerts` hypertable. |
| `propose_fleet_intervention` | **HITL Gated** | Operator Only | Generates a structured action payload (`action_type`, `route_id`, `target_vehicle_id`, `target_stop_id`, `rationale`) and triggers the LangGraph human approval interrupt. |

---

## 6. Human-in-the-Loop (HITL) Approval Workflow

To demonstrate safe agentic autonomy during the academic viva `[Doc]/[Rec]`:

1. **Proposal & Pause:** When `Operator Intelligence` calls `propose_fleet_intervention`, LangGraph saves the checkpoint state in `MemorySaver` and pauses before executing the command, returning `approval_status: "PENDING"` and the `pending_action` card to the Next.js frontend.
2. **Administrator Decision:** The dashboard renders an **Operator Action Approval Card** with **[Approve Action]** and **[Reject]** buttons.
3. **Resumption (`POST /api/agent/approve`):**
   * If **Approved**: FastAPI resumes the LangGraph thread, logs the simulated command in TimescaleDB (`alerts` / `operator_actions` audit log), optionally injects a reserve bus or headway adjustment into the simulator, and confirms execution.
   * If **Rejected**: FastAPI resumes the thread with rejection feedback, and the agent acknowledges the cancellation without mutating state.

---

## 7. Folder Structure & Implementation Roadmap

```text
bmtc-transit-intelligence/
├── backend/
│   ├── services/
│   │   └── transit_insight_service.py  # Controlled FastAPI service layer querying TimescaleDB
│   ├── agent/
│   │   ├── state.py                    # BusPulseAgentState TypedDict definition
│   │   ├── tools.py                    # 5 Read-Only Shared Insight tools + 1 HITL proposal tool
│   │   ├── prompts.py                  # System prompts for Coordinator, Commuter, and Operator
│   │   ├── coordinator.py              # Intent classifier, conditional router, and response synthesizer
│   │   ├── workers.py                  # Commuter Assistant & Operator Intelligence nodes
│   │   └── graph.py                    # Compiled LangGraph StateGraph with MemorySaver & HITL interrupt
│   └── api/
│       └── agent_routes.py             # POST /api/agent/chat & POST /api/agent/approve
└── frontend/
    └── src/components/
        └── BusPulseAgentDrawer.tsx     # Chat UI, Commuter/Operator mode toggle, Tool traces, HITL Approval Card
```

### Step-by-Step Implementation Sequence
* **Step 1 — Controlled FastAPI Insight Service (`transit_insight_service.py`):** Implement clean, read-only SQL query functions against TimescaleDB for occupancy, predictions, stop ETAs, and headways.
* **Step 2 — Shared Insight Tools (`agent/tools.py`):** Wrap the service functions as LangChain/LangGraph `@tool` definitions with strict Pydantic schemas.
* **Step 3 — CWD Nodes & Prompts (`agent/coordinator.py`, `agent/workers.py`, `agent/prompts.py`):** Build the Coordinator conditional routing logic, Commuter Assistant node, and Operator Intelligence node.
* **Step 4 — LangGraph Assembly & HITL (`agent/graph.py`, `api/agent_routes.py`):** Wire the `StateGraph` with `MemorySaver` thread persistence and `interrupt_before` for operator action approval.
* **Step 5 — Frontend Copilot UI (`BusPulseAgentDrawer.tsx`):** Add Commuter/Operator persona switcher, live tool-execution badges, and the interactive HITL Approve/Reject card.

---

## 8. Acceptance Criteria & Viva Demonstration Scenarios

| Demo ID | Persona | Sample Viva Prompt | Expected Agent Behavior & Verification |
| :--- | :--- | :--- | :--- |
| **DEMO-1** | **Commuter** | *"I am at Indiranagar on Route 335E heading to Domlur. Should I take the next bus or wait for the following one?"* | Coordinator routes to **Commuter Assistant** $\rightarrow$ calls `compare_upcoming_buses_at_stop` & `analyze_occupancy_and_predictions` $\rightarrow$ compares live & LightGBM predicted occupancy of both buses and recommends the less crowded option. |
| **DEMO-2** | **Operator (Analysis)** | *"Why is Route 335E experiencing overcrowding alerts right now?"* | Coordinator routes to **Operator Intelligence** $\rightarrow$ calls `get_active_operational_alerts`, `analyze_occupancy_and_predictions`, and `analyze_headway_and_delays` $\rightarrow$ explains the crowding spike using verified boarding and headway numbers. |
| **DEMO-3** | **Operator (HITL Action)** | *"Recommend and execute an intervention to relieve crowding at Domlur on Route 335E."* | **Operator Intelligence** calls `propose_fleet_intervention` $\rightarrow$ Graph **pauses** (`PENDING`) $\rightarrow$ UI displays Approval Card $\rightarrow$ Examiner clicks **Approve** $\rightarrow$ Action executes and logs to DB. |

---

## 9. Amendments (approved plan 2026-11-19)

**Decisions:** the assistant uses **Google Gemini (free tier)** behind one setting (`LLM_PROVIDER`, `LLM_MODEL`, `GOOGLE_API_KEY` in the gitignored `.env`). Approve and Reject are **simulated and logged**: the decision is written to the new table `operator_actions`; the simulator and Spark are never touched (Phase 1 stays frozen). The LLM only understands the question, chooses tools and words the answer; every figure comes from a deterministic tool.

| # | The PRD said | The real system | Decision |
| :--- | :--- | :--- | :--- |
| P1 | Tier `CRITICAL` | Levels are LOW, MODERATE, HIGH (85 % and above) | HIGH everywhere. |
| P2 | "Current vs +5 min predicted occupancy" | The model predicts the next stop | "Forecast at the next stop". |
| P3 | ETA / "arrives in 2 mins" | No arrival times are stored | Distance is given as a number of stops; the prompt forbids inventing times. |
| P4 | Seated / standing split | Not stored | Not used. |
| P5 | Demo "Indiranagar on Route 335E heading to Domlur" | No stop called Indiranagar exists; "Domlur" exists, and Domlur to Marathahalli Bridge is not a trip in either direction | Demos use verified pairs, e.g. Domlur to Kempegowda Bus Station on V-335E (8 stops). Exact stop names win over longer names that contain them ("Domlur" vs "Domlur Flyover"). |
| P6 | "Route 335E / Route 1" | Routes are V-335E, 500-D, V-500CA | Tools accept the short name or id ("335E", "v-335e", "1097"); an unknown or ambiguous name returns the valid routes or the candidates and the model asks the user. |
| P7 | 5 read tools + 1 gated tool | `headway_sec` is NULL when unknown; delay is in telemetry; no ETA | Tools return headway where known and say so otherwise. Bunching below 180 s and gaps above 900 s are settings; late means more than 5 minutes behind. |
| P8 | `interrupt_before=["execute_fleet_action"]` | Current LangGraph uses `interrupt()` with a checkpointer and `Command(resume=...)` | `interrupt()` in the node `await_approval`; resume with the person's decision. |
| P9 | The Coordinator classifies with the LLM | Free tiers allow only a few requests a minute | Routing costs **no** model call: the Commuter/Operator toggle decides, and "auto" uses a keyword rule. A question costs about 2-3 model calls (choose tools, answer). A busy model is retried once, then a clear message is shown. |
| P10 | `operator_actions` / `alerts` audit | Table did not exist | New plain table `operator_actions` (the only table the API writes). |
| P11 | (added) | The model could state a wrong number | **Grounding check**: every percentage, "N stops" and "N min" in a reply must appear in a tool result of the same turn (or in the user's own message); leftovers are returned as `ungrounded_numbers` and the dashboard shows a warning. |
| P12 | (added) | Conversations live in memory | Memory is `InMemorySaver` per `thread_id`: lost when the API restarts. A proposal waiting for approval is lost too; approving then returns 409 "Nothing is waiting...". |

**What the assistant can and cannot do (as built):** Commuter: find which direction links two stops, compare the next buses at a stop (loads, forecasts, which is least crowded), check one bus or a route. Operator: the same plus alerts, spacing/lateness, and **propose** one of DISPATCH_RESERVE_BUS, HOLD_AT_STOP_FOR_HEADWAY, SHORT_TURN_BUS. A proposal pauses the conversation; a person approves or rejects; only then is a row written. It never changes the running pipeline.
