# Agent Evaluation and Execution Visualization

## Branch and review status

The active Git branch was verified as `agentic-evaluation-ui`. This document summarizes a read-only review of the existing codebase. No tests or live pipeline runs were performed during that review.

## Architectural assessment

### Graph routing and ReAct execution

The LangGraph workflow starts at a coordinator that selects either the Commuter or Operator specialist. The dashboard’s explicit role is honored. In automatic mode, keyword rules select the Operator specialist for operational questions, with Commuter as the default. Each specialist repeatedly calls its role-scoped tools or returns a final answer. The recursion limit bounds repeated calls.

### Tools and TimescaleDB

Both specialists can look up route corridors, compare upcoming buses, inspect occupancy and predictions, and analyze headways and delays. The Operator specialist also sees operational alerts and can propose fleet interventions. Service functions resolve route and stop names, query TimescaleDB-backed transit data, and return structured evidence.

### State, memory, and checkpointing

Conversation messages accumulate in graph state, while each model call receives a recent window of up to 16 messages. The runtime uses an in-memory LangGraph checkpointer and serializes requests per conversation thread. Conversations and pending approvals are lost when the API restarts. Operator decisions are recorded in the database.

### Numerical grounding and human approval

After an answer, the graph checks percentages, stop counts, and minute claims against numbers in that turn’s tool outputs and the user’s question. This catches unsupported numbers, though it does not ensure a figure is correctly associated with a specific bus. A validated intervention pauses for approval. Approval or rejection resumes the graph and records a simulated decision in the action log. Pending proposals and final decisions currently skip the numerical grounding check.

### API and dashboard

The agent API exposes status, chat, approval, and action history endpoints. The Next.js dashboard already provides role-specific conversations, tool traces, grounding warnings, approval controls, and an action log. Tool traces show arguments and outputs after a request finishes or pauses. The current API does not expose the order of LangGraph node executions.

## Recommended implementation plan

1. **Capture execution events per turn.** Collect LangGraph node updates during chat and approval. Return an additive run identifier and ordered events. Preserve the identifier through approval and resume. Record specialist selection, worker visits, tool-node visits, pauses, decisions, and completion. Show multiple tool calls within a tool-node visit as separate children.

2. **Visualize the execution path.** Add a compact timeline to the existing assistant drawer. Reuse the current tool trace and approval card components. When a paused action resumes, append the decision and audit ID to the original turn. Keep the flow compatible with the existing request and response model.

3. **Add a repeatable evaluation report.** Use the scripted model and isolated TimescaleDB fixtures for three scenarios: commuter bus comparison, operator crowding diagnosis, and an intervention that pauses for approval. Produce a small JSON report and show expected and observed behavior with pass, fail, or skipped status on an evaluation page. Optional Gemini runs can supplement the scripted scenarios, while only live runs measure Gemini’s tool selection.

4. **Fix a tool-result status issue before scoring.** In corridor validation, some calls pass an object containing `ok=True` into the failure helper, which overwrites the intended `ok=False`. Make failure status authoritative and test incomplete stop pairs and impossible route legs.

## Acceptance criteria

- The timeline shows specialist selection, each tool visit, returned evidence, and the answer. Explicit-role and automatic routing are independently covered.
- The commuter scenario checks the suggested bus against seeded tool output. An injected unsupported percentage raises a grounding warning. Missing or skipped grounding checks are not counted as passes.
- An intervention pauses without adding an action row. Approval and rejection each create exactly one matching row, and repeating a decision creates no additional row.
- Scripted scenarios can run without a Gemini key. Missing database or live fleet prerequisites are reported as skipped with a reason.

## Relevant files

- `backend/agent/graph.py` — LangGraph nodes, edges, role routing, tool loop, approval interrupt, and grounding.
- `backend/agent/state.py` and `backend/agent/runtime.py` — conversation state, in-memory checkpointing, request handling, and approval resume.
- `backend/agent/tools.py`, `backend/agent/service.py`, and `backend/queries.py` — role-scoped tools, transit logic, and database queries.
- `backend/agent/grounding.py` — numeric claim checks.
- `backend/routers/agent.py` and `backend/agent/schemas.py` — agent HTTP endpoints and request/response types.
- `frontend/src/components/AssistantDrawer.tsx`, `ToolTrace.tsx`, and `ApprovalCard.tsx` — assistant UI and reusable execution evidence components.
- `tests/agent/fakes.py`, `tests/agent/conftest.py`, and `tests/agent/test_live_gemini.py` — scripted model, database fixtures, and live demonstration scenarios.

