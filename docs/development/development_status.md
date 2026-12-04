# Development Status

_Last updated: 2026-11-19_

## Current Phase
Phase 1 (GTFS + simulation) is COMPLETE and FROZEN (tag `phase-1-frozen`). Phase 2 (Kafka) is COMPLETE (tag `phase-2-complete`). **Phase 3 (Spark Structured Streaming, LightGBM, TimescaleDB) is COMPLETE in code and tests (milestones M0-M8): TC-S01 to TC-S06 and TC-K05 pass.** Phase 3 is committed and tagged `phase-3-complete`. **Phase 4 (FastAPI + WebSocket + Next.js dashboard) is built and was reviewed on screen by the owner; Phase 5 (AI assistant: LangGraph + Gemini + human approval) is built and tested with a scripted model (M0-M4). NOT yet done: the run against the real Gemini model (needs the owner's free API key in `.env`), then the live demo and the commit.** The AI agent moved to Phase 5 (Phase 4 ships only a placeholder).

## Completed
- PRD review and clarification (Batches 1 and 2).
- Approved amendments recorded in Phase 1 PRD §7, Phase 2 PRD §8, Master PRD §11.
- `simulator/route_manager.py` (distance -> lat/lon, stop bands) and `simulator/passenger_sim.py` (seeded Poisson boarding/alighting, capacity clamps). Alighting happens first, then boarding into the room left; last stop empties the bus.
- `simulator/vehicle_sim.py`: per-bus state machine (AT_STOP, IN_TRANSIT, COMPLETED layover), timetable-calibrated leg speeds, dwell, delay, staggered fleet (Phase 1 PRD A17-A23).
- `simulator/event_generator.py` (validated events, repeatable IDs, defect injection) and `simulator/controller.py` (warm-up, start/stop/pause/resume/reset/speed, console dry run; run with `python -m simulator.controller --dry-run --hours 1 --no-wait`). Phase 1 PRD A24-A26.
- `tools/calibrate_demand.py` (measure and tune demand; `python -m tools.calibrate_demand --tune --write`) and `Bus.advance()` fast path. Phase 1 PRD A27-A29. Demand now: lambda_base 2.453, off_peak_multiplier 0.15, alighting_rate 0.12, five demand periods (peak and shoulder split at 09:00 / 18:00); nominal_dwell_sec 19 (A27-A30).
- Phase 2 (Kafka), see Phase 2 PRD B7-B14: `docker-compose.yml` (apache/kafka 4.1.1, KRaft), `config/kafka_config.yaml` + `simulator/models/kafka_config.py`, `infra/kafka/create_topics.py`, `simulator/kafka_publisher.py`, `--publish` / `--defects` flags on `simulator.controller`, `tools/demo_consumer_group.py`, `tools/spark_readiness_check.py`, `README.md` run guide.
- Project scaffold: `.venv`, `requirements.txt`, `pytest.ini`, `.gitignore`, `config/sim_config.yaml`.
- `simulator/models/config.py` and `simulator/models/events.py` (telemetry and passenger-flow schemas).
- `simulator/gtfs_loader.py`, writing `data/gtfs_processed/` (routes, trips, stops, route_stop_visits, shapes, manifest).
- Step 0 findings: GTFS feed = unofficial community feed Vonter/bmtc-gtfs (from Namma BMTC app), downloaded to `data/gtfs_raw/` (~200 MB extracted). Has direction_id, shapes with shape_dist_traveled, stop_times with times. 4434 routes; 2343 have both directions with >=15 stops and shapes.
- Feed licence: ODbL 1.0 (attribution required; share-alike if an adapted database is published).
- Notes: real routes have 35-46 stops/direction, so the 15 stops must be sampled; open files with encoding="utf-8" (route names contain a special arrow char).

- Routes LOCKED (2026-11-08): V-335E (1097), 500-D (1066), V-500CA (1695). 15-stop limit removed: all stops per direction are used (Phase 1 PRD A5, A9–A12).
- Fleet estimate from GTFS (trips in progress at peak): V-335E 21, 500-D 43, V-500CA 32; avg one-way trip ~95–104 min. Simulation uses 10 buses/route (synthetic).

## Phase 3 Progress (approved plan 2026-11-09, roadmap M0-M8)
- **All milestones done.** Decisions and measurements are in Phase 3 PRD §7.
  - M0 DONE: amendments D1-D4 and C1-C17 recorded in Phase 3 PRD §7 (Spark in Docker; DB-backed state cache; next-stop horizon; 3 crowding levels LOW/MODERATE/HIGH, which supersede Phase 1 A2 and the Master PRD 4 levels).
  - M1 DONE: `timescaledb` service in `docker-compose.yml` (image `timescale/timescaledb:2.30.2-pg17`), `.env.example` (real `.env` is gitignored), `config/pipeline_config.yaml` + `simulator/models/pipeline_config.py`, `db/init_schema.sql` (4 GTFS tables + 6 hypertables), `db/db_writer.py` (idempotent `ON CONFLICT DO UPDATE`, one transaction per batch, in-batch duplicates collapsed), `db/apply_schema.py`, new `db` pytest marker, `psycopg2-binary==2.9.13`. GTFS reference tables are created but still empty: the loader comes with M6, when the next-stop lookup needs it.
  - M2 DONE: `ml/features.py` (feature definitions, `StopVisit`, `FeatureState` with headway and recent net flow, `training_examples`, `load_leg_lengths`). Decisions F1-F7 in Phase 3 PRD §7.4. One module replaces the planned `streaming/feature_state.py`. A bug found and fixed on the way: pruning net-flow history by stop number deleted a bus's history at the start of its next trip; it now prunes by time (regression test added).
  - M2 follow-up: `stops_remaining` removed as redundant, so there are 8 features (the PRD had 7).
  - M3 DONE: `ml/generate_training_data.py`, `ml/train_lightgbm.py`, `ml/model.py`, `ml/models/lgbm_occupancy_v1.{txt,json}` (committed on purpose, 753 KB). Decisions T1-T6 in Phase 3 PRD §7.5. **TC-S03 PASS** on the test day: LightGBM MAE 1.914 / RMSE 2.863 vs persistence 2.593 / 4.431 and profile baseline 2.132 / 3.241. CSV instead of Parquet; `lightgbm` only (no scikit-learn, no pyarrow).
  - M0-M3 committed as `a9738bf`.
  - M4 DONE: Spark runs in Docker. `infra/spark/Dockerfile` + `requirements.txt` (image `bmtc-spark:4.3.0`, 1.8 GB, no pandas on purpose), compose service `spark` (profile `spark`), second Kafka listener `INTERNAL://kafka:29092` (Phase 2 PRD B16, approved), `tests/unit/test_spark_image.py`, new Docker TC-K05 test. Decisions S1-S6 in Phase 3 PRD §7.6. **TC-K05 now PASSES** via Docker (Spark read 10 messages from Kafka). Connector 4.3.0 and `dropDuplicatesWithinWatermark` verified.
  - M5 DONE: `streaming/validation.py`, `streaming/spark_schemas.py`, `streaming/spark_streaming_job.py`, `spark:` settings in `config/pipeline_config.yaml`, tests `tests/unit/test_event_validation.py` and `tests/spark/` (3 end-to-end tests in Docker). Decisions J1-J10 in Phase 3 PRD §7.7. **TC-S01 PASS, TC-S02 PASS**, plus a watermark-across-restart test. The two input topics were reset (old test messages deleted) and the real tables now hold the 0.5-hour demo run (10,800 telemetry + 329 passenger rows); `checkpoints/` holds that run's Spark state.
  - M6 DONE: `streaming/enrichment.py`, `streaming/output_models.py`, `db/gtfs_reference.py`, `db/queries.py`, `crowding` and `prediction` settings, the job now enriches each batch, stores 4 tables in one transaction and publishes `occupancy-state` and `predictions` to Kafka. Decisions P1-P9 in Phase 3 PRD §7.8. **TC-S06 PASS.** Feature memory raised from 30 to 60 minutes after a test found a replay gap (model unchanged). The GTFS reference tables are loaded in the real database (additive).
  - NOT done in M6: a long end-to-end run with a live accuracy measurement. It needs a reset of the demo data (4 topics, 4 tables, `checkpoints/`), which I did not do without your OK. `checkpoints/` from the M5 demo is stale for the new job: delete it before the next real run.
  - M6 committed as `954712b` together with M4 and M5.
  - M7 DONE (commit pending): alert rules and `AlertEvent` (`streaming/enrichment.py`, `streaming/output_models.py`), 5-minute summaries recomputed with `time_bucket` in the same transaction (`db/windows.py`, `upsert_many(after_write=...)`), unknown-route robustness, `alerts` topic output. Decisions W1-W7 in Phase 3 PRD §7.9. **TC-S05 PASS: alert stored 2.56 s after the event (limit 5 s).** Test cleanup rebuilds the 5-minute summaries of the test hours from the remaining real events, so `window_aggregate` now holds 18 rows derived from the M5 demo data (3 routes x 6 windows).
  - M8 DONE (commit pending): `tests/spark/test_crash_recovery.py`, final documentation (Phase 3 PRD §7.10 with the TC-S01 to TC-S06 acceptance table; README clean-reset section). **TC-S04 PASS at two crash points** (events waiting, and killed the instant a batch was committed): nothing lost, nothing duplicated, results equal a run without a crash, the second run resumed (handled 60 of 90 events) instead of starting over.
  - Still not done (optional): a long end-to-end run with a live accuracy measurement on a full simulated day. It needs the clean reset described in the README (it deletes data), so it waits for the owner's OK. The stale `checkpoints/` folder from the M5 demo should be deleted first.

## Phase 4 Progress (approved plan 2026-11-19)
- M0 DONE: amendments A1-A9 in Phase 4 PRD section 7; new table `gtfs_route_shapes` (which polyline belongs to which leg); API packages installed and pinned in `requirements.txt` (fastapi 0.165.0, uvicorn 0.54.0, httpx 0.28.1, websockets 17.4).
- M1-M3 DONE (backend, `backend/`): REST `GET /api/health, /routes, /stops, /fleet/live, /vehicles/{id}, /alerts, /routes/{id}/analytics, /trip, /system/metrics`; `POST /api/agent/chat` answers 501 (Phase 5); `WS /ws/live` with SNAPSHOT, FLEET_UPDATE, NEW_ALERT and STATUS frames from one database poller (1 s). Run: `.venv\Scripts\python -m uvicorn backend.main:app_factory --factory --port 8000`.
- Kafka lag (A7): Spark has no consumer group, so lag = topic end offset minus the offsets in Spark's last completed batch (`checkpoints/events`). Checked live: lag 0 on all 6 partitions.
- Found by the tests: with the database down the live bridge sent one STATUS and then went silent. Fixed: the heartbeat continues while the database is down.
- Live check against the real database (the 0.5 h demo data): `/api/fleet/live` returns 30 buses, `/api/routes` 3 routes x 2 directions (36-46 stops, 249-407 polyline points per leg), WebSocket snapshot with 30 buses then STATUS heartbeats. `occupancy_state`, `predictions` and `alerts` are empty for the real buses, so occupancy and forecasts show as empty until a live run.
- M4-M6 DONE (frontend, `frontend/`): Next.js 16 + React 19 + TypeScript 5.9 + Tailwind 4 + react-leaflet 5 + Recharts 3, one app with a top toggle **Commuter | Operator** (decision 2026-11-19), a disabled AI assistant drawer (Phase 5), and a restrained design (neutral palette, one blue accent, green/amber/red only for crowding, one pulse animation on very full buses). Commuter: pick route, then From and To stop (direction is worked out from the two stops, after owner feedback 2026-11-19) -> the map highlights the stretch and its stops; the panel lists first the buses COMING to the From stop (the ones you can catch, nearest 3) and then the buses already ahead of you on the stretch (positions and loads, no arrival times). Operator: alerts (click selects the bus), fleet list fullest first with route tabs, route summary chart, data-pipeline card (rows stored, Spark lag per partition, rejected events). Both: a bus card with load, forecast, speed, delay and a load/forecast chart. Status light: Live / No new data / Offline / Database down; a banner appears if the connection is lost and the screen recovers by itself.
- Frontend checks run: `npx tsc --noEmit` clean; `npx vitest run` 31 passed (live-state reducer, reconnect backoff, trip selection rules, chart rows, crowding helpers, status wording, list order); `next build` succeeds. With the API and the production build running: page 200, CORS allows port 3000, `/api/trip` returns 11 stops and 2 buses on a real leg, an invalid trip gives 422.
- NOT yet verified: how the screen looks and behaves in a browser (no browser tool was available), and the live behaviour with moving buses, occupancy, forecasts and alerts (needs the clean reset and a live simulator + Spark run: M7).

## Phase 5 Progress (approved plan 2026-11-19; full plan in `docs/phase_5_implementation_plan.md`)
- M0 DONE: packages pinned (langgraph 1.2.23, langchain-core 1.8.3, langchain-google-genai 4.5.1); amendments P1-P12 in Phase 5 PRD section 9; table `operator_actions`; settings `backend/agent/settings.py` (key only from env/.env, hidden in repr and JSON).
- M1 DONE: `backend/agent/service.py` (name resolution for routes and stops with candidates and suggestions, the 5 read tools, proposal check, audit write); one write method `Database.insert_returning` (the API's only write path).
- M2 DONE: `backend/agent/graph.py` (coordinator without a model call, commuter and operator workers with their own tools, tool loop, `interrupt()` approval pause, execute node, grounding check), `prompts.py`, `grounding.py`, `llm.py`.
- M3 DONE: `backend/agent/runtime.py` + `backend/routers/agent.py`: `GET /api/agent/status`, `POST /api/agent/chat`, `POST /api/agent/approve`, `GET /api/agent/actions`; limits (500 characters, 10 questions a minute per conversation, recursion limit), per-conversation lock, clear errors (503 not configured, 429 busy, 409 wrong state, 422 bad input, 502 model failure).
- M4 DONE: `frontend/` AssistantDrawer (follows the Commuter/Operator toggle, one conversation each, example questions, "How I got this answer" tool trace, figure warning, approval card with Approve/Reject, new chat), operator "Operator decisions" list.
- Safety checked by deliberately breaking the code (all 4 caught): a proposal skipping the pause, a rejection recorded as approval, no block on new questions while an action waits, a grounding check that always passes.
- M5 PARTLY DONE (real Gemini, 2026-11-19, on the saved demo data; simulator and Spark stopped): `list_models` works with the owner's key. `gemini-2.5-flash` (the old default) is listed but refused: "no longer available to new users". `gemini-3.8-flash` and `3.7-flash` timed out (504), `3.5-flash` answered "high demand" (503); **`gemini-3.1-flash-lite` answers in about 2 s and calls tools correctly**, so it is now the default and `.env` selects it. Live scenarios (`pytest -m llm -s`): DEMO-1 (commuter: next bus or wait) PASSED, used `compare_upcoming_buses_at_stop`, answer matched the database (BMTC_R1_10: 2 stops away, LOW 7 %), nothing ungrounded. DEMO-2 (operator: why crowded) PASSED, used alerts + occupancy + headway tools; the quoted service gaps (950 to 1470 s) and the LOW levels match the database; it named 4 of the 10 buses that had alerts, so the answer was incomplete but not wrong. DEMO-3 (propose an action): the first run proposed a dispatch and paused for approval (PENDING_APPROVAL, nothing written), but its reason came from an OLD alert (09:56 simulator time) while every bus is now LOW. A prompt rule was added (alerts are past events: give their time and compare with the current load). After that the assistant correctly refused to propose an action because no bus is crowded, so the DEMO-3 live test now SKIPS when nothing is crowded. **Still to show: DEMO-3 approve/reject with real Gemini, and a live run.** That needs the clean reset (it deletes the saved demo data) plus the simulator and Spark running for about 10 minutes so buses become crowded.

## Pending
- Phase 4 M7: open the dashboard in a browser, run the live demo (simulator + Spark) and check TC-U01 to TC-U06.
- Phase 5 M5: set `GOOGLE_API_KEY`, run the live scenarios and a manual demo; record the real results here.

## Architectural Decisions
| Decision | Detail |
| :--- | :--- |
| Schemas | Phase 1 §5 is source of truth; `direction_id` added. |
| Kafka client | `confluent-kafka`, `partitioner='murmur2_random'`. |
| Routes | 3 fixed round-trip routes in config (not UI-selectable). |
| Layout | Project root = current folder; see Phase 1 PRD §7.5. |
| Groups | `spark-transit-pipeline`, `fastapi-live`, `spark-occupancy-demo`. |
| Speed model | Each leg's off-peak base speed is solved from its GTFS time; peak = base x 0.88 (synthetic). |
| Bus position | On the route line at the point nearest the stop. |
| Delay | Against the GTFS timetable, measured from each leg's own departure. |
| Terminal | Direction 0 follows GTFS (V-335E starts at Majestic); 120 s layover, status COMPLETED. |
| Synthetic values | Speed, demand, dwell and delay parameters are synthetic assumptions. |

## Open Issues
- RESOLVED 2026-11-09 (Phase 3 PRD D1-D4): prediction horizon = next stop; Spark state = foreachBatch + DB-backed cache; Spark runs in Docker; 3 crowding levels.
- LLM provider — deferred to a later phase.
- Spark on Windows: PySpark 4.3.0 on the host still cannot start (no `winutils.exe`, B15), by design. RESOLVED by running Spark in Docker (D1, milestone M4): TC-K05 passes there. The host-side TC-K05 test stays skipped.
- Verified at M4: connector `spark-sql-kafka-0-10_2.13:4.3.0` and `dropDuplicatesWithinWatermark` exist. The Context7 documentation server still needs authorisation; versions were checked against Maven Central, Docker Hub and the installed PySpark instead.
- The Spark image needs about 1.8 GB and a ~10 minute first build (PySpark is a 456 MB download). Remove it with `docker image rm bmtc-spark:4.3.0` when not needed.
- Kafka message timestamp is the real send time, not `event_timestamp` (PRD 4.1 changed by B12): Kafka 4.x refuses messages dated over 1 hour ahead of its clock. Phase 3 must read event time from the JSON `event_timestamp`, not from Kafka's timestamp column.
- Demo data: the two input topics were reset on 2026-11-09 and hold the 0.5-hour demo run (11,677 messages incl. defects); the database holds the matching raw rows (10,800 telemetry, 329 passenger), 18 five-minute summaries and the GTFS reference. `occupancy_state`, `predictions` and `alerts` are empty for the real buses. To start clean see README "Start the pipeline from a clean slate". `checkpoints/` from the M5 run is stale for the current job: delete it before running the job on the real topics.
- Docker Desktop must be running; after a restart start the services again with `docker compose up -d kafka timescaledb` (volumes keep the data).
- Kafka output delivery is at-least-once (Phase 3 PRD §7.10 R5); consumers must treat messages as idempotent (`source_event_id` / `alert_id` identify them).
- A hard-killed consumer is replaced after about 6.7 s (session timeout 6 s), slower than the PRD's 5 s for a clean leave (B10).
- Known observations, not bugs (Phase 1 PRD A30): delay up to +24 min at stops on evening-peak legs (more dwell at crowded stops plus 12% slower peak speed); up to 202 m position jump between legs at a terminal (GTFS uses different stops per direction).
- Calibration noise: tiny parameter changes move occupancy by 1-2 points (Poisson draws change), so do not over-tune. The tuner prints metrics for unrounded values but writes rounded ones; run `python -m tools.calibrate_demand` after `--write` to see the real numbers.

## Environment (verified)
Python 3.12.10, Docker 29.0.1, Java 17, Git 2.51. Run everything with `.venv\Scripts\python`.

## Latest Test Results
2026-11-19 (Phase 5 M0-M4, scripted model, no real key): `pytest -m "not spark and not llm"`: **693 passed, 0 failed** (120 s; TimescaleDB and Kafka running). New: 84 agent tests (`tests/agent`: tools 39, graph 20, API 25) and 21 pure unit tests (`tests/unit/test_agent_pure.py`). Frontend: `npx vitest run` **56 passed** (6 files), `tsc` clean, `next build` OK. Live Gemini tests (`-m llm`, key added later the same day): 2 passed, 1 skipped (see Phase 5 Progress M5); the other results above were run without the key. Spark suite not re-run (no Spark code changed). Two older tests were repaired: the 501 placeholder test became "503 with how to set the key", and a WebSocket test that raced the poller now waits for it (a latent race in the test, not in the server).
2026-11-19 (Phase 4 frontend, M4-M6): `npx vitest run` 26 passed in 4 files; `npx tsc --noEmit` clean; `next build` OK. Python side unchanged: 586 passed.
2026-11-19 (Phase 4 backend, M0-M3): `pytest -m "not spark"`: **586 passed, 0 skipped** in 104 s (TimescaleDB and Kafka running). New: 63 tests: 42 API tests against a throw-away database schema (`tests/api`: network, live state, WebSocket, metrics) and 21 unit tests (`test_live_diff.py`, `test_metrics.py`, shape mapping). Two tests were checked by deliberately breaking the code (a stale forecast shown for a later stop; the 15-minute silence window): both mutations were caught. WebSocket tests ran 4 times in a row without a failure. The Spark suite was not re-run (no Spark code changed).
2026-11-10 (after M7): `pytest -m "not spark"`: 523 passed (includes 22 database tests with the 9 new TC-D09 to D12 window tests, and 27 new alert/window-grid unit tests). Spark tests in Docker: all 6 of `tests/spark` passed (TC-S01, TC-S02, watermark, TC-S06, and the 2 new TC-S05 tests) and the Docker TC-K05 test passed. The host-Windows TC-K05 variant is skipped by design (needs winutils). Total executed and passed: 530; skipped: 1. After Docker Desktop was restarted the containers had to be started again (`docker compose up -d`); the data in the volumes was intact.
2026-11-09 (after M6): `pytest -m "not spark"`: 487 passed. Spark tests (`pytest tests/spark`, run in Docker): TC-S06 passed (1 run, 82 s) and TC-S01, TC-S02 and the watermark test passed again after the job grew (3 tests, 329 s): 4 of 4. New unit tests: enrichment (replay, batching, restart parity, missing next stop), output messages, GTFS reference rows; new database tests TC-D06 to TC-D08 (GTFS load twice adds nothing, next-stop lookup, start-up query).
2026-11-09 (after M5): `pytest -m "not spark"`: 435 passed (26 new: 25 in `test_event_validation.py` plus the settings test). Spark tests (`pytest tests/spark`, about 5.5 min, run in Docker): 3 passed. TC-K05 Docker test passed earlier today (unchanged). Not re-run together in one command because the full run would exceed the 10-minute tool limit; run `pytest -q` yourself to see the combined total.
2026-11-09 (after M4): `pytest` 410 collected: 409 passed, 1 skipped (the host-Windows variant of TC-K05, which needs winutils; the Docker variant PASSES). New: 7 image/compose tests and the Docker TC-K05 test. After the Kafka listener change the Phase 2 Kafka tests were re-run live: 24 passed (partition spread still 7/15/8, lag 0 -> 150 -> 0, crash recovery 6.19 s). `docker compose run --rm spark python -m tools.spark_readiness_check`: PASS, no pandas warning, about 70 s per run.
2026-11-09 (after M3): `pytest` 402 collected: 401 passed, 1 skipped (TC-K05). New: 18 unit tests (`test_training.py`: chronological split, metrics, baselines, model wrapper, table writer), 5 artifact tests (`test_model_artifact.py`: the saved model beats persistence and the profile baseline on the test day, feature list matches, training twice gives an identical model) and 1 generator test (same seed gives a byte-identical file). **TC-S03: PASS**, see Phase 3 PRD §7.5 for the full table. Data: 118,873 examples from 7 days; training takes about 5 s.

2026-11-09 (after M2): `pytest` 383 collected: 382 passed, 1 skipped (TC-K05). New: 29 feature unit tests (`tests/unit/test_features.py`: values, headway, net flow, last-stop rule, replay safety, no use of later events, labels paired by vehicle, input-order independence) and 5 real-feed tests (`tests/integration/test_features_real_feed.py`: every label is the same bus's next stop and strictly later, ranges, determinism). The leakage and replay tests were checked by deliberately breaking the code in memory (a forward-looking net flow and a latest-only headway): both mutations were caught. Real-data smoke: 1 simulated day = 17,864 passenger events, 16,967 training examples, persistence MAE about 2.6 points, headway missing for 1.4 % of examples.

2026-11-09 (after M1): `pytest` 349 collected: 348 passed, 1 skipped (TC-K05, Spark cannot start on this machine). New: 40 unit tests (`test_pipeline_config`, `test_db_writer`, including a check that the writer's table registry matches `db/init_schema.sql`) and 9 database tests TC-D01 to TC-D05 against the live TimescaleDB 2.30.2: schema applies twice, 6 hypertables; the same batch written twice adds no rows; a replayed row overwrites; in-batch duplicates collapse; a batch with one bad row stores nothing; no scratch schemas left behind. With the database unreachable the 9 database tests are skipped, and `db.apply_schema` with no password exits with a clear message.

Earlier:
2026-11-09: `pytest` 300 collected: 299 passed, 1 skipped (TC-K05 real Spark run: skipped because Spark cannot start on this machine, see B15; the check script itself reports FAIL, exit code 2). Phase 1 results as before (peak 55.9%, off-peak 19.8%, crowded 5.9%). Phase 2 with the live broker: TC-K01 pass (5 topics, 3 partitions, RF 1, leader 1, retention as specified, auto-create off). TC-K02 pass (50 events for one bus on one partition with offsets rising by 1; broker partition equals Python murmur2 for all 30 buses; spread 7/15/8). TC-K03 pass (1->3 consumers 2.2 s, 3->2 1.0 s, crash recovery 6.7 s). TC-K04 pass (lag 0 -> 150 -> 0, 150 events replayed, none lost). End to end: 2,226 events sent = delivered; broker offsets (13,483 telemetry, 420 passenger-flow) equal the publisher's counts across two runs; with defects on, 11,677 sent vs 11,129 unique (Kafka keeps the duplicates). With no broker, the Kafka tests are skipped and `--publish` exits with code 1 and a clear message in about 5 s.

## Next Recommended Task
0. Phase 5 M5, remaining: with the owner's OK for the clean reset, start the simulator (speed 10) and the Spark job, wait until buses are crowded, then try the three scenarios in the drawer (including Approve and Reject) and run `pytest -m llm -s` again.
1. Open http://localhost:3000 and look at both views (see README "Run the dashboard"). Report anything confusing or broken; fix it.
2. Before the end-to-end demo (M7): the clean-slate reset plus a live simulator + Spark run, so occupancy, forecasts and alerts exist for the real buses (deletes data: needs the owner's OK).
3. Commit the backend (only when the owner says so).
- 2026-11-10 (end of Phase 3): non-Spark 523 passed; Spark suite 9 passed, 1 skipped (host-Windows TC-K05, by design) in about 7 min. TC-S04 passes at both crash points. Spark start-up fixed by mounting the Ivy cache at `/root/.ivy2.5.2` (62 s -> 5 s).

## Dashboard restyle for the presentation (2026-11-30)

- Dark navy theme with violet-to-cyan accents, soft cards, darkened map tiles, matching chart colours. Crowding colours (green / amber / red) unchanged.
- New `frontend/src/components/SummaryTiles.tsx`: buses live, seats available, very crowded (counted from the live feed). Test: `summary.test.tsx`.
- No backend, API or data-flow changes.
- Verified: frontend tests 69/69, type check and production build pass; layout screenshots taken without the API running. Not yet checked with live data.

## Fix: bus icons moved, stopped, moved (2026-11-30)

- Cause: new positions reach the dashboard about every 3 s (median measured on the live demo; Spark micro-batches take 2.5-6 s against a 2 s trigger), but the icon slide was fixed at 0.9 s. Spark lag stayed bounded (about 160-360 messages), so it was not falling further behind.
- Fix (frontend only): the slide now lasts about as long as the gap between updates (`frontend/src/lib/glide.ts`); sliding is off while the map zooms.
- Trade-off: the icon shows a position up to one update old, and moves in a straight line between positions.
- Not changed: Spark batch speed.

## 2026-12-01: Pre-demo verification

**Tests run:** unit + integration 524 passed; db, api, agent, kafka 178 passed, 1 skipped (host-Windows Spark check); frontend 74 passed, type check clean; Spark 8 of 8 passed (see below). Live Gemini test file not run.

**Spark crash tests (TC-S04):** both failed on the first run because the real `passenger_flow` table held demo data with newer event times than the test data. The restart seeding takes the newest `state_seed_hours` of ALL stored events, so the test buses' history was not rebuilt. Both passed after the tables were cleared. This is a test-isolation limitation: run `tests/spark` on a clean database.

**Live run (same steps as start_demo.bat, run by hand):** 30 buses on the WebSocket about every 3 s; API, dashboard and pipeline page answered; one broken JSON message was quarantined; no errors in Spark, API or simulator logs; no browser errors on either page; three assistant scenarios worked with real Gemini (proposal rejected).

**Not verified:** start_demo.bat itself, a full 12-hour run, clicking through the UI (trip planner, assistant panel, approve button), map zoom.

**Open gaps:** far-future timestamps and GPS outside Bengaluru are accepted; numeric text is converted.

## 2026-12-04: One place for pipeline health

- Decision (owner approved): the **Pipeline** page (`/pipeline`, header link) is the only place for pipeline health. The "Data pipeline" card was removed from the Operator panel because it repeated the per-partition Spark lag and confused the audience. The Operator view now covers only operations: alerts, fleet, route summary, action log.
- The two things only the card showed (rows stored per table, rejected events) moved to the Pipeline page as `frontend/src/components/StoredDataCard.tsx` (same `/api/system/metrics` endpoint, every 5 s). `PipelineCard.tsx` deleted. No backend changes.
- Verified: `npx tsc --noEmit` clean; `npx vitest run` 76 passed (2 new tests: stored rows + rejected count, database down); `next build` OK.
- Not verified: how both screens look in a browser (API, Docker and the web server were not running, and no browser tool was available).
