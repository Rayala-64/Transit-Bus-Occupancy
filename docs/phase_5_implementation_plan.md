# Plan: Phase 5 - Bus-Pulse AI assistant (LangGraph, Gemini, human approval)

## Context
Phases 1-4 are built (Phase 4 backend + dashboard are uncommitted but working: 586 Python tests, 31 frontend tests). The dashboard has a Commuter | Operator toggle and a disabled "AI assistant" drawer, and `POST /api/agent/chat` answers 501. Phase 5 replaces that placeholder with a real assistant, as the syllabus (AI373TA) asks: tool calling, routing between specialists (Coordinator-Worker-Delegator), memory, and human-in-the-loop (HITL) approval.

**Why an LLM at all:** it understands free-form questions ("should I wait for the next bus?"), chooses which data to fetch, and phrases the answer. It does **no arithmetic and states no numbers of its own**: every figure comes from deterministic tools that read TimescaleDB through the existing `backend/queries.py`. The dashboard already shows these numbers, so the assistant adds convenience and is the course's agentic-AI deliverable.

Decisions made with the user:
| Topic | Decision |
| :--- | :--- |
| Design | **Option A**: LangGraph with a coordinator, a Commuter worker and an Operator worker, shared tools, memory per thread, HITL approval. |
| Model | **Google Gemini free tier**, behind one setting (`LLM_PROVIDER`, `LLM_MODEL`, key in gitignored `.env`) so it can be switched later. |
| Approve/Reject | **Simulated and logged**: Approve writes an audit row and shows "executed"; Reject writes a refusal. The simulator and Spark are never touched (Phase 1 stays frozen). |

## Corrections to the Phase 5 PRD (record as amendments P1-P10 in a new section 9)
| # | PRD says | Reality | Fix |
| :--- | :--- | :--- | :--- |
| P1 | Tier `CRITICAL` | Levels are LOW / MODERATE / HIGH (>= 85 %) | Use HIGH everywhere. |
| P2 | "Current vs **+5 min** prediction" | The model predicts the **next stop** (D3) | Say "forecast at the next stop". |
| P3 | ETA and "arrives in 2 mins" | No arrival times are stored | Use "N stops before you" (as the dashboard does). The prompt forbids inventing times. |
| P4 | "Seated / standing split" | Not stored | Not used. |
| P5 | Demo: "Indiranagar on Route 335E heading to Domlur" | **No stop named Indiranagar exists**; Domlur has 3 stops, all on V-335E (both directions) | Demo prompts use real stops, verified at M5 (e.g. a Domlur stop and its neighbours on V-335E). |
| P6 | "Route 335E / Route 1" naming | Routes are V-335E, 500-D, V-500CA (ids 1097, 1066, 1695) | Tools accept the short name or id and resolve it; unknown names return the 3 valid routes. |
| P7 | 5 read-only tools + 1 HITL tool, "headway gaps" | `occupancy_state.headway_sec` exists (NULL when unknown); delay lives in telemetry; no ETA | Tools return headway where known and say "unknown" otherwise. Bunching < 180 s, gap > 900 s (PRD thresholds, kept in config). |
| P8 | `interrupt_before=["execute_fleet_action"]` | Current LangGraph guidance is the `interrupt()` function + `Command(resume=...)` with a checkpointer | Use `interrupt()` (verified in docs at M0). |
| P9 | Coordinator classifies intent with the LLM | A free tier allows only a few requests per minute (5-15 RPM reported) | **Routing costs zero model calls**: the persona toggle picks the worker; "auto" uses a keyword classifier. A question takes about 2-3 model calls. |
| P10 | `operator_actions` / `alerts` audit | Table does not exist | New plain table `operator_actions` (not a hypertable). |

## Architecture
```
Browser drawer --POST /api/agent/chat {thread_id, message, role}--> FastAPI --> LangGraph (MemorySaver, key = thread_id)
                                                                    coordinator (no LLM) --> commuter_agent | operator_agent
                                                                    worker <-> ToolNode (read-only tools -> backend/queries.py)
                                                                    operator_agent --propose_fleet_intervention--> await_approval  (interrupt() = PAUSE)
Browser Approve/Reject --POST /api/agent/approve {thread_id, decision}--> resume --> execute_fleet_action (writes operator_actions) --> final message
```
- **State** (`BusPulseAgentState`, TypedDict): `messages`, `role` (commuter | operator | auto), `delegated_to`, `tool_traces` (tool name, input, output, shown in the UI), `pending_action`, `approval_status` (PENDING | APPROVED | REJECTED).
- **Workers:** prebuilt-style ReAct loop per worker (model with tools -> ToolNode -> model ...), `recursion_limit` 8 so a confused model cannot loop forever. The worker's last message is the answer (no separate synthesizer model call); a deterministic final node attaches `tool_traces` and runs the grounding check.
- **Memory:** `MemorySaver` keyed by `thread_id` (follow-ups like "what about its next stop?" work). In-memory: lost when the API restarts; acceptable for the demo and stated in the docs. One thread id per persona so Commuter and Operator chats do not mix.
- **Guardrails:** (1) system prompts forbid arithmetic and invented numbers or times; (2) tool inputs are Pydantic-validated; (3) **grounding check**: after the reply, extract every percentage/number and verify it appears in some tool output of this turn; the response carries `ungrounded_numbers: [...]` and the UI shows a small warning if any; (4) tool outputs are treated as data, never as instructions; (5) message length capped (500 chars) and a per-thread rate limit (about 10 messages/minute) to protect the free quota; (6) only `propose_fleet_intervention` can lead to a write, and only after an explicit human approve.
- **Why `def` endpoints + sync graph:** the existing `Database` is synchronous and FastAPI already runs `def` endpoints in a thread pool, so `graph.invoke` fits with no async rewrite.

## Tools (`backend/agent/tools.py`; built by `make_tools(db, catalog, settings)` so they use the app's connection pool)
All return small JSON-able dicts with the label already written ("level": "HIGH") so the model only has to repeat them.
| Tool | Mode | Used by | Reuses |
| :--- | :--- | :--- | :--- |
| `get_route_corridor_info(route, from_stop?, to_stop?)` | read | both | `load_route_catalog` + the same direction logic as the frontend `resolveLeg` (port to Python, tested against the same cases); returns ordered stops, direction, buses on the route; ambiguous names return candidates so the model asks the user |
| `compare_upcoming_buses_at_stop(route, stop)` | read | commuter, operator | `plan_trip`/`fleet_snapshot`: the next 2-3 buses before the stop: stops away, load now, forecast at next stop |
| `analyze_occupancy_and_predictions(vehicle_id? | route)` | read | both | `vehicle_detail`, `fleet_snapshot`: load, level, forecast, last stops |
| `analyze_headway_and_delays(route)` | read | both (mainly operator) | new query on `occupancy_state.headway_sec` + telemetry `delay_sec`; flags bunching/gaps with thresholds from config |
| `get_active_operational_alerts(route?)` | read | operator | `recent_alerts` |
| `propose_fleet_intervention(action_type, route, vehicle?, stop?, rationale)` | **HITL** | operator only | validates route/vehicle/stop exist and action type is one of `DISPATCH_RESERVE_BUS`, `HOLD_AT_STOP_FOR_HEADWAY`, `SHORT_TURN_BUS`; **does not execute**: sets `pending_action` and triggers the pause |

New SQL goes into `backend/queries.py` (the file the Phase 4 plan reserved for this); nothing else reads the database.

## Approval flow and audit table
`operator_actions(action_id PK, decided_at TIMESTAMPTZ, sim_time TIMESTAMPTZ, status, action_type, route_id, target_vehicle_id, target_stop_id, rationale, thread_id)`. Created in `db/init_schema.sql` (idempotent), plain table. `Database` gets one write method `execute(...)` (commits); it is the **only** write path in the API and is used only by `execute_fleet_action`. Reject writes a row with status `REJECTED` and no other effect. `GET /api/agent/actions` lists recent rows so the operator view can show "what was approved". Note: `tests/unit/test_db_writer.py` compares every `CREATE TABLE` with the writer registry, so that test gets a third category (`API_ONLY = ["operator_actions"]`).

## API (replaces the 501 stub in `backend/routers/agent.py`)
| Path | Body -> Response |
| :--- | :--- |
| `POST /api/agent/chat` | `{thread_id, message, role}` -> `{thread_id, reply, delegated_to, tool_traces[], status: "DONE" | "PENDING_APPROVAL", pending_action?, ungrounded_numbers[]}` |
| `POST /api/agent/approve` | `{thread_id, decision: "approve" | "reject"}` -> `{reply, status: "DONE", action_id?}`; 409 if nothing is pending |
| `GET /api/agent/actions?limit=` | audit log, newest first |
Errors are explicit: 503 "AI assistant is not configured (set GOOGLE_API_KEY in .env)", 429 "The free AI quota is busy; wait a minute" (also for our own rate limit), 422 for bad input (empty/too long message, bad role), 502 for other model failures. Model call = one retry with short backoff on a 429, then the friendly error. The LLM is built once at start-up from settings and injected (`create_app(..., llm=...)`), so tests pass a scripted fake.

## Frontend (extends `frontend/src/components`, no new framework)
- `AssistantDrawer.tsx` replaces `CopilotDrawer.tsx`: message list, input, **role follows the top toggle** (labelled "Answering as: Commuter/Operator"), example chips per role using verified real stops, typing indicator, clear error messages, "New chat" button (new thread id).
- `ToolTrace.tsx`: an expandable "How I got this answer" under each reply listing the tools called and their results (this is what makes the grounding visible to examiners).
- `ApprovalCard.tsx`: shows the proposed action, route, bus, stop and rationale with **Approve** and **Reject**; after the decision it shows the outcome; both buttons disable while the request is in flight.
- `lib/agent.ts` (typed client + reducer for chat state) with vitest tests; types added to `types/transit.ts` mirroring `backend/agent/schemas.py`.
- Operator view gets a small "Approved actions" list from `/api/agent/actions` (audit trail).

## Files
New: `backend/agent/{__init__,settings,state,tools,prompts,graph,grounding,llm}.py`, `backend/agent/schemas.py`, `tests/agent/**`, `frontend/src/components/{AssistantDrawer,ToolTrace,ApprovalCard}.tsx`, `frontend/src/lib/agent.ts`.
Changed: `backend/queries.py` (headway + upcoming-bus queries), `backend/db.py` (`execute`), `backend/routers/agent.py`, `backend/main.py` (LLM + graph at start-up), `backend/settings.py`, `db/init_schema.sql`, `requirements.txt`, `.env.example`, `pytest.ini` (marker `llm`), `tests/unit/test_db_writer.py`, `frontend/src/components/{Dashboard,Header}.tsx`, README, `development_status.md`, Phase 5 PRD (amendments section).
Reused: `backend/queries.py` (`fleet_snapshot`, `bus_snapshot`, `vehicle_detail`, `recent_alerts`, `plan_trip`, `load_route_catalog`, `route_analytics`), `RouteCatalog`, `Database`, `ApiSettings`/`effective_environment` (.env reading), `tests/api/{conftest,seed}.py`, `CrowdingSettings` thresholds.

## Dependencies (need your permission to install, like the pip install in Phase 4)
`langgraph`, `langchain-core`, `langchain-google-genai` (and its `google-genai`). **Versions and the current Gemini model id are not yet verified** (search results disagreed; langchain-google-genai >= 3.1 is needed for Gemini 3 tool calling). M0 checks PyPI and the official docs, then pins exact versions. You also need a free key from Google AI Studio put in `.env` as `GOOGLE_API_KEY` (never committed).

## Roadmap (each step ends with tests and a status update; commit only when asked)
| M | Milestone | Acceptance |
| :--- | :--- | :--- |
| M0 | Verify versions/model id/`interrupt` API; install + pin; PRD amendments P1-P10; `operator_actions` table; settings (`LLM_PROVIDER`, `LLM_MODEL`, key, rate limit, thresholds) | schema applies twice; dependency import smoke test; unit test that a missing key gives the clear 503 |
| M1 | Tools + new queries (+ Python port of `resolveLeg`) | TC-AG-01 each tool correct on a seeded scratch DB: unknown route/bus/stop gives a helpful empty result, ambiguous stop returns candidates, no crash on an empty DB |
| M2 | Graph: coordinator, two workers, ToolNode loop, grounding check, `tool_traces` | TC-AG-02..05 with a **scripted fake LLM** (no key, no cost): routing by role and by keywords, correct tool sequence, memory follow-up resolves "its", recursion limit stops a looping model, an invented number is flagged |
| M3 | HITL + audit + API endpoints + errors + rate limit | TC-AG-06..09: proposal pauses with PENDING and **no row written**; approve writes exactly one row; reject writes a REJECTED row and changes nothing else; approve with nothing pending is 409; double approve is idempotent (second call 409); restart of the graph on the same thread works |
| M4 | Frontend drawer, trace, approval card, audit list | vitest for chat reducer and card states; `tsc` + `next build` clean; manual check list below |
| M5 | Live run with real Gemini + demo scripts + docs | DEMO-1..3 (adapted, see P5) run once against the live pipeline; results and model id recorded honestly; README "Run the assistant" section; status file |

Time: about 6-8 working days for one person; M1 (tools) and M4 (frontend) can run in parallel after the tool output shapes are fixed in `schemas.py`.

## Testing strategy and acceptance
- **No-key tests (the bulk, run in CI/host):** tools on a scratch schema (reuse `tests/api/seed.py`); graph with a scripted fake chat model that returns fixed tool calls then a fixed reply; API through `TestClient` with the fake injected.
- **Safety tests that matter most:** nothing is written before approval; reject never mutates; an unapproved proposal cannot be executed by calling the tool again; reply numbers not found in tool output are flagged; the fake model asking for a non-existent tool or bad arguments yields a clean error message, not a crash.
- **Live test (marker `llm`, skipped without a key, run manually):** the three demo prompts against real Gemini and the running pipeline; check the tool order and that the numbers match what the dashboard shows. Free-tier rate limits may force a pause between prompts.
- **Acceptance (adapted from the PRD):** DEMO-1 commuter "take the next bus or wait?" -> routes to Commuter, calls upcoming-bus + occupancy tools, recommends the less crowded option with numbers equal to the dashboard; DEMO-2 operator "why is route X crowded?" -> alerts + occupancy + headway tools, explanation uses only returned numbers; DEMO-3 operator "relieve crowding at <stop>" -> proposal card, PENDING, Approve -> action logged and listed; Reject -> acknowledged, nothing logged as approved. Plus TC-AG-01..09 above all pass, and the Phase 1-4 suites still pass (586 + 31).
- Honest reporting rule stays: a test is "passed" only if it ran; live-model results are reported separately from fake-model results.

## Risks and gaps
| Risk | Mitigation |
| :--- | :--- |
| Free-tier rate limit (5-15 requests/min reported; limits changed in late 2025) interrupts a live demo | Zero-call routing, about 2-3 calls per question, one retry then a friendly message, optional pause between demo prompts; model id switchable in one setting |
| Gemini tool-calling quirks (thought signatures need a recent langchain-google-genai) | Pin a version that handles them; the live test at M5 is the proof |
| Model states a wrong number or invents an arrival time | Grounding check + prompt rules + tool outputs that already contain the final labels; UI warning if a number is ungrounded |
| `MemorySaver` loses chats and a pending approval on API restart | Documented; approve returns a clear "nothing pending" and the card says to ask again. (A durable checkpointer is a later option.) |
| Stop names ambiguous or misspelled (Domlur has 3 stops) | Tool returns candidates; prompt tells the model to ask the user to choose |
| Demo data: the database now holds a finished 36-minute run; occupancy/forecasts exist but the simulator is stopped | M5 starts the pipeline again (simulator + Spark) so the assistant sees live data; the clean reset needs your OK again if the data should be wiped first |
| API key leakage | Key only in `.env` (gitignored), never logged, never sent to the frontend; `.env.example` has a placeholder |
| Scope creep (simulator actually changing, durable memory, streaming replies) | Out of scope; recorded as future work |

## Verification (end to end)
1. `.venv\Scripts\python -m pytest -q -m "not spark and not llm"` passes (Phase 1-4 tests plus the new agent tests); `cd frontend && npm test && npx tsc --noEmit && npx next build` pass.
2. Start TimescaleDB, Kafka, the API, the dashboard, the simulator and Spark; set `GOOGLE_API_KEY` in `.env`.
3. In the dashboard: Commuter -> open the assistant, ask the DEMO-1 question, open "How I got this answer", compare each number with the bus card. Operator -> DEMO-2, then DEMO-3, click Approve, see the row in "Approved actions" and in `operator_actions`; repeat with Reject and confirm no new APPROVED row.
4. Stop the API key (unset it) and confirm the drawer shows the "not configured" message instead of failing.

## Open items (not blocking M0-M3)
Exact Gemini model id and quota numbers (checked at M0); whether to show the grounding warning to commuters or only to operators; durable memory; letting an approved action reach the simulator (Phase 1 stays frozen).
