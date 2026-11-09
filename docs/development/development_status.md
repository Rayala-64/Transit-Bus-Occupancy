# Development Status

_Last updated: 2026-11-09_

## Current Phase
Phase 1 is COMPLETE and FROZEN (git tag `phase-1-frozen`). Phase 2 (Kafka) is COMPLETE for the mandatory tests (git tag `phase-2-complete`): broker, topics, publisher, consumer-group demo, TC-K01 to TC-K04 pass against the live broker. The optional TC-K05 (Spark reads Kafka) is NOT passed: blocked on this Windows machine by a missing Hadoop `winutils.exe` (Phase 2 PRD B15). Next: Phase 3.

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

## In Progress
- **Phase 3 (approved plan 2026-11-09, roadmap M0-M8).**
  - M0 DONE: amendments D1-D4 and C1-C17 recorded in Phase 3 PRD §7 (Spark in Docker; DB-backed state cache; next-stop horizon; 3 crowding levels LOW/MODERATE/HIGH, which supersede Phase 1 A2 and the Master PRD 4 levels).
  - M1 DONE (not yet committed): `timescaledb` service in `docker-compose.yml` (image `timescale/timescaledb:2.30.2-pg17`), `.env.example` (real `.env` is gitignored), `config/pipeline_config.yaml` + `simulator/models/pipeline_config.py`, `db/init_schema.sql` (4 GTFS tables + 6 hypertables), `db/db_writer.py` (idempotent `ON CONFLICT DO UPDATE`, one transaction per batch, in-batch duplicates collapsed), `db/apply_schema.py`, new `db` pytest marker, `psycopg2-binary==2.9.13`. GTFS reference tables are created but still empty: the loader comes with M6, when the next-stop lookup needs it.
  - M2 DONE (not yet committed): `ml/features.py` (feature definitions, `StopVisit`, `FeatureState` with headway and recent net flow, `training_examples`, `load_leg_lengths`). Decisions F1-F7 in Phase 3 PRD §7.4. One module replaces the planned `streaming/feature_state.py`. A bug found and fixed on the way: pruning net-flow history by stop number deleted a bus's history at the start of its next trip; it now prunes by time (regression test added).
  - M2 follow-up: `stops_remaining` removed as redundant, so there are 8 features (the PRD had 7).
  - M3 DONE (not yet committed): `ml/generate_training_data.py`, `ml/train_lightgbm.py`, `ml/model.py`, `ml/models/lgbm_occupancy_v1.{txt,json}` (committed on purpose, 753 KB). Decisions T1-T6 in Phase 3 PRD §7.5. **TC-S03 PASS** on the test day: LightGBM MAE 1.914 / RMSE 2.863 vs persistence 2.593 / 4.431 and profile baseline 2.132 / 3.241. CSV instead of Parquet; `lightgbm` only (no scikit-learn, no pyarrow).
  - M0-M3 committed as `a9738bf`.
  - M4 DONE (not yet committed): Spark runs in Docker. `infra/spark/Dockerfile` + `requirements.txt` (image `bmtc-spark:4.3.0`, 1.8 GB, no pandas on purpose), compose service `spark` (profile `spark`), second Kafka listener `INTERNAL://kafka:29092` (Phase 2 PRD B16, approved), `tests/unit/test_spark_image.py`, new Docker TC-K05 test. Decisions S1-S6 in Phase 3 PRD §7.6. **TC-K05 now PASSES** via Docker (Spark read 10 messages from Kafka). Connector 4.3.0 and `dropDuplicatesWithinWatermark` verified.
  - M5 DONE (not yet committed): `streaming/validation.py`, `streaming/spark_schemas.py`, `streaming/spark_streaming_job.py`, `spark:` settings in `config/pipeline_config.yaml`, tests `tests/unit/test_event_validation.py` and `tests/spark/` (3 end-to-end tests in Docker). Decisions J1-J10 in Phase 3 PRD §7.7. **TC-S01 PASS, TC-S02 PASS**, plus a watermark-across-restart test. The two input topics were reset (old test messages deleted) and the real tables now hold the 0.5-hour demo run (10,800 telemetry + 329 passenger rows); `checkpoints/` holds that run's Spark state.
  - M6 DONE (not yet committed): `streaming/enrichment.py`, `streaming/output_models.py`, `db/gtfs_reference.py`, `db/queries.py`, `crowding` and `prediction` settings, the job now enriches each batch, stores 4 tables in one transaction and publishes `occupancy-state` and `predictions` to Kafka. Decisions P1-P9 in Phase 3 PRD §7.8. **TC-S06 PASS.** Feature memory raised from 30 to 60 minutes after a test found a replay gap (model unchanged). The GTFS reference tables are loaded in the real database (additive).
  - NOT done in M6: a long end-to-end run with a live accuracy measurement. It needs a reset of the demo data (4 topics, 4 tables, `checkpoints/`), which I did not do without your OK. `checkpoints/` from the M5 demo is stale for the new job: delete it before the next real run.
  - Next: M7 (overcrowding alerts on threshold crossing, window summaries, `alerts` table and topic; TC-S05).
- Phase 3 order: M7 state + inference + outputs, M7 alerts + windows (TC-S05), M8 crash recovery (TC-S04) and tag.

## Pending
- Phase 2: docker-compose (Kafka KRaft), create_topics, kafka_publisher, demo_consumer_group, spark_readiness_check, tests.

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
- The real topics currently hold test data from manual runs (about 13,500 telemetry and 420 passenger-flow messages). Wipe with `docker compose down -v` before a demo or the Phase 3 work.
- A hard-killed consumer is replaced after about 6.7 s (session timeout 6 s), slower than the PRD's 5 s for a clean leave (B10).
- Known observations, not bugs (Phase 1 PRD A30): delay up to +24 min at stops on evening-peak legs (more dwell at crowded stops plus 12% slower peak speed); up to 202 m position jump between legs at a terminal (GTFS uses different stops per direction).
- Calibration noise: tiny parameter changes move occupancy by 1-2 points (Poisson draws change), so do not over-tune. The tuner prints metrics for unrounded values but writes rounded ones; run `python -m tools.calibrate_demand` after `--write` to see the real numbers.

## Environment (verified)
Python 3.12.10, Docker 29.0.1, Java 17, Git 2.51. Run everything with `.venv\Scripts\python`.

## Latest Test Results
2026-11-09 (after M6): `pytest -m "not spark"`: 487 passed. Spark tests (`pytest tests/spark`, run in Docker): TC-S06 passed (1 run, 82 s) and TC-S01, TC-S02 and the watermark test passed again after the job grew (3 tests, 329 s): 4 of 4. New unit tests: enrichment (replay, batching, restart parity, missing next stop), output messages, GTFS reference rows; new database tests TC-D06 to TC-D08 (GTFS load twice adds nothing, next-stop lookup, start-up query).
2026-11-09 (after M5): `pytest -m "not spark"`: 435 passed (26 new: 25 in `test_event_validation.py` plus the settings test). Spark tests (`pytest tests/spark`, about 5.5 min, run in Docker): 3 passed. TC-K05 Docker test passed earlier today (unchanged). Not re-run together in one command because the full run would exceed the 10-minute tool limit; run `pytest -q` yourself to see the combined total.
2026-11-09 (after M4): `pytest` 410 collected: 409 passed, 1 skipped (the host-Windows variant of TC-K05, which needs winutils; the Docker variant PASSES). New: 7 image/compose tests and the Docker TC-K05 test. After the Kafka listener change the Phase 2 Kafka tests were re-run live: 24 passed (partition spread still 7/15/8, lag 0 -> 150 -> 0, crash recovery 6.19 s). `docker compose run --rm spark python -m tools.spark_readiness_check`: PASS, no pandas warning, about 70 s per run.
2026-11-09 (after M3): `pytest` 402 collected: 401 passed, 1 skipped (TC-K05). New: 18 unit tests (`test_training.py`: chronological split, metrics, baselines, model wrapper, table writer), 5 artifact tests (`test_model_artifact.py`: the saved model beats persistence and the profile baseline on the test day, feature list matches, training twice gives an identical model) and 1 generator test (same seed gives a byte-identical file). **TC-S03: PASS**, see Phase 3 PRD §7.5 for the full table. Data: 118,873 examples from 7 days; training takes about 5 s.

2026-11-09 (after M2): `pytest` 383 collected: 382 passed, 1 skipped (TC-K05). New: 29 feature unit tests (`tests/unit/test_features.py`: values, headway, net flow, last-stop rule, replay safety, no use of later events, labels paired by vehicle, input-order independence) and 5 real-feed tests (`tests/integration/test_features_real_feed.py`: every label is the same bus's next stop and strictly later, ranges, determinism). The leakage and replay tests were checked by deliberately breaking the code in memory (a forward-looking net flow and a latest-only headway): both mutations were caught. Real-data smoke: 1 simulated day = 17,864 passenger events, 16,967 training examples, persistence MAE about 2.6 points, headway missing for 1.4 % of examples.

2026-11-09 (after M1): `pytest` 349 collected: 348 passed, 1 skipped (TC-K05, Spark cannot start on this machine). New: 40 unit tests (`test_pipeline_config`, `test_db_writer`, including a check that the writer's table registry matches `db/init_schema.sql`) and 9 database tests TC-D01 to TC-D05 against the live TimescaleDB 2.30.2: schema applies twice, 6 hypertables; the same batch written twice adds no rows; a replayed row overwrites; in-batch duplicates collapse; a batch with one bad row stores nothing; no scratch schemas left behind. With the database unreachable the 9 database tests are skipped, and `db.apply_schema` with no password exits with a clear message.

Earlier:
2026-11-09: `pytest` 300 collected: 299 passed, 1 skipped (TC-K05 real Spark run: skipped because Spark cannot start on this machine, see B15; the check script itself reports FAIL, exit code 2). Phase 1 results as before (peak 55.9%, off-peak 19.8%, crowded 5.9%). Phase 2 with the live broker: TC-K01 pass (5 topics, 3 partitions, RF 1, leader 1, retention as specified, auto-create off). TC-K02 pass (50 events for one bus on one partition with offsets rising by 1; broker partition equals Python murmur2 for all 30 buses; spread 7/15/8). TC-K03 pass (1->3 consumers 2.2 s, 3->2 1.0 s, crash recovery 6.7 s). TC-K04 pass (lag 0 -> 150 -> 0, 150 events replayed, none lost). End to end: 2,226 events sent = delivered; broker offsets (13,483 telemetry, 420 passenger-flow) equal the publisher's counts across two runs; with defects on, 11,677 sent vs 11,129 unique (Kafka keeps the duplicates). With no broker, the Kafka tests are skipped and `--publish` exits with code 1 and a clear message in about 5 s.

## Next Recommended Task
Phase 3 (Spark Structured Streaming, LightGBM, TimescaleDB): first decide how Spark runs on this machine (see Open Issues), then write the plan and get approval. Resolve the deferred items (prediction horizon, Spark state approach). Optionally close TC-K05 once Spark runs.
