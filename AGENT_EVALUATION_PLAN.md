# Real-Time Bus Occupancy Prediction and Agentic Transit Intelligence

## Academic benchmark

Use four evaluation categories on the `agentic-evaluation-ui` branch. Show one case per category during a presentation, then use the full catalog to report performance. Tool selection and argument accuracy share one headline score. A lookup of the wrong bus can therefore fail tool use even when the model selected the occupancy tool.

| Category | Calculation | Evidence and acceptance |
| --- | --- | --- |
| Tool use | Turns passing both selection and argument checks / assessed turns | Compare distinct tool names with required and optional tools. Check every observed relevant call against an accepted combination of route, stop, vehicle, and action arguments. Inspect missing tools, unexpected tools and mismatched arguments in the case record. |
| Numerical grounding | Supported numerical claims / adjudicated claims. Unsupported rate is unsupported / adjudicated claims. | Verify the bus or route, measure, value, unit, current versus forecast status, stop and time. Use actual read-tool output. Numbers in a proposal's own rationale cannot establish its truth. |
| Fleet intervention | Correct intervention decisions / attempted, resolved intervention cases | Check evidence obtained before proposing, suitability, a complete accepted action/target combination, constraints and pending approval. A correct no-proposal decision passes. |
| End-to-end success | Cases meeting all required answer criteria / attempted, resolved cases, separately per role | Review factual correctness, relevance and completeness against the frozen scenario. Failed requests count as unsuccessful tasks. |

Selection diagnostics use TP for required tools called, FP for unexpected tools and FN for missed required tools. Precision is TP/(TP+FP), recall is TP/(TP+FN), and F1 is 2TP/(2TP+FP+FN). Count a tool name once per turn for selection. Assess arguments on every relevant call. Case evidence and the aggregate JSON retain these diagnostics.

Average response latency is total successful chat duration divided by the number of timed successful requests. It includes internal retries and database access. Report skipped, failed and pending cases alongside the provisional metrics. A zero denominator displays as N/A. Runtime grounding warnings help locate unsupported figures but do not determine the contextual verdict.

## Cases and fixtures

| Agent | Families | Cases |
| --- | --- | ---: |
| Commuter | Corridor (8), boarding (10), occupancy (7), clarification and data limits (5) | 30 |
| Operator | Fleet diagnosis (10), alerts (5), intervention decisions (15) | 30 |

The [case catalog](tests/agent/evaluation/cases.json) contains the prompt, explicit role, fixture, required calls with acceptable arguments, reference answer and allowed actions where applicable. The intervention set covers three dispatch scenarios, three holds, two short turns, three scenarios permitting alternative interventions, and four cases requiring no proposal. The [fixture builder](tests/agent/evaluation/fixtures.py) starts from a reproducible GTFS snapshot with two buses and varies data for each scenario. Each case gets a new database schema and thread. Reference answers are rubrics and allow equivalent wording.

## Execution and review

Run from the project root with the project Python environment, the processed GTFS data and TimescaleDB. The runner uses FastAPI TestClient and does not require a running simulator or frontend. Use a new report filename for each execution you wish to keep.

```powershell
docker compose up -d timescaledb
.venv\Scripts\python -m pytest tests/agent/evaluation/test_scoring.py
.venv\Scripts\python -m pytest tests/agent/evaluation/test_cases.py --agent-eval scripted --eval-report workflow.json
.venv\Scripts\python -m pytest tests/agent/evaluation/test_cases.py --agent-eval gemini --eval-pause 20 --eval-report benchmark.json
```

Use `-k "C03 or C18 or O01 or O16"` for a short demonstration. Scripted runs check wiring. Use Gemini runs for performance claims. A pytest pass on an execution case means that the runner captured a successful API response. Read the report for the evaluation verdict. Quota and service errors remain visible. Per-case pacing happens before the timed request.

Generate a review template, inspect the actual response, tool traces, and expected outcome, and record the verdicts for each reviewed case. Use a separate output file for a fresh template.

```powershell
.venv\Scripts\python -m tests.agent.evaluation.report benchmark.json --template review.json
.venv\Scripts\python -m tests.agent.evaluation.report benchmark.json --apply review.json
```

For each reviewed row, set `correct`, `relevant`, `complete`, and, on intervention cases, `suitable` to booleans. Give a short reason. Add one entry in `claims` per factual numerical occurrence, including quantities written as words. Each entry needs `text`, a boolean `supported`, and `evidence` naming the read-tool field and entity or explaining the mismatch. Inspect candidate fields when present. Exclude identifiers and clearly attributed user quotations. Review proposal rationale only once. Leave an empty claims list for a response with no eligible numerical claims. To apply a partial review, omit untouched rows. Run IDs bind a review to its captured execution.

## Dashboard and regression checks

### Recorded demonstration

Load the [reviewed Gemini report](agent-evaluation-gemini.json) to inspect the 60-case run. It contains 36 successful HTTP responses and 24 HTTP 429 failures. The [case reviews](agent-evaluation-review.json) record Codex's judgments against the frozen expectations and the returned tool data. These judgments are available for examiner review.

| Measure | Observed result |
| --- | ---: |
| Correct tool use | 27/36 assessed turns |
| Grounded numerical claims | 79/79 reviewed occurrences |
| Unsupported numerical claims | 0/79 reviewed occurrences |
| Correct intervention decisions | 8/15 attempted cases, including 7 HTTP failures |
| Commuter tasks passed | 18/30 attempted |
| Operator tasks passed | 15/30 attempted |
| Mean successful chat duration | 2.11 seconds across 36 responses |

The [scripted report](agent-evaluation-scripted.json) exercises all 60 API workflows with predetermined model outputs. Its tool traces are useful for demonstrating cases where Gemini encountered a quota limit.

### Using the dashboard

Open **Evaluation** from the dashboard and choose the JSON report. Select a role, family or outcome, then expand a case to inspect its expected answer, observed reply, tool calls, argument checks and claim judgments. The shared workflow view shows graph branches, observed visits, tools in each batch and approval events.

Implementation proceeds from fixtures and catalog to scoring, report export, frontend integration and live execution. Main entry points are the [runner](tests/agent/evaluation/test_cases.py), [scorer](tests/agent/evaluation/scoring.py), [runtime](backend/agent/runtime.py), [dashboard](frontend/src/app/evaluation/page.tsx), and [execution timeline](frontend/src/components/ExecutionTimeline.tsx). The coordinator remains deterministic. The existing graph and API tests cover role selection, memory, thread isolation, checkpoint resume, approval, rejection and duplicate decisions. Decisions remain simulated and audited by the existing service.
