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
- Nothing mid-way. Waiting for the decision on how to run Spark on this Windows machine and approval of the Phase 3 plan.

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
- Prediction horizon (next stop vs +5m) — deferred to Phase 3.
- LLM provider, Spark state approach — deferred to Phase 3.
- **Spark on Windows (blocks Phase 3):** PySpark 4.3.0 is installed but cannot start: `HADOOP_HOME` unset, no `winutils.exe` (B15). Choose one: install a matching winutils.exe and set HADOOP_HOME (third-party binary), or run Spark in Docker or WSL. Spark checkpoints will hit the same problem.
- Kafka message timestamp is the real send time, not `event_timestamp` (PRD 4.1 changed by B12): Kafka 4.x refuses messages dated over 1 hour ahead of its clock. Phase 3 must read event time from the JSON `event_timestamp`, not from Kafka's timestamp column.
- The real topics currently hold test data from manual runs (about 13,500 telemetry and 420 passenger-flow messages). Wipe with `docker compose down -v` before a demo or the Phase 3 work.
- A hard-killed consumer is replaced after about 6.7 s (session timeout 6 s), slower than the PRD's 5 s for a clean leave (B10).
- Known observations, not bugs (Phase 1 PRD A30): delay up to +24 min at stops on evening-peak legs (more dwell at crowded stops plus 12% slower peak speed); up to 202 m position jump between legs at a terminal (GTFS uses different stops per direction).
- Calibration noise: tiny parameter changes move occupancy by 1-2 points (Poisson draws change), so do not over-tune. The tuner prints metrics for unrounded values but writes rounded ones; run `python -m tools.calibrate_demand` after `--write` to see the real numbers.

## Environment (verified)
Python 3.12.10, Docker 29.0.1, Java 17, Git 2.51. Run everything with `.venv\Scripts\python`.

## Latest Test Results
2026-11-09: `pytest` 300 collected: 299 passed, 1 skipped (TC-K05 real Spark run: skipped because Spark cannot start on this machine, see B15; the check script itself reports FAIL, exit code 2). Phase 1 results as before (peak 55.9%, off-peak 19.8%, crowded 5.9%). Phase 2 with the live broker: TC-K01 pass (5 topics, 3 partitions, RF 1, leader 1, retention as specified, auto-create off). TC-K02 pass (50 events for one bus on one partition with offsets rising by 1; broker partition equals Python murmur2 for all 30 buses; spread 7/15/8). TC-K03 pass (1->3 consumers 2.2 s, 3->2 1.0 s, crash recovery 6.7 s). TC-K04 pass (lag 0 -> 150 -> 0, 150 events replayed, none lost). End to end: 2,226 events sent = delivered; broker offsets (13,483 telemetry, 420 passenger-flow) equal the publisher's counts across two runs; with defects on, 11,677 sent vs 11,129 unique (Kafka keeps the duplicates). With no broker, the Kafka tests are skipped and `--publish` exits with code 1 and a clear message in about 5 s.

## Next Recommended Task
Phase 3 (Spark Structured Streaming, LightGBM, TimescaleDB): first decide how Spark runs on this machine (see Open Issues), then write the plan and get approval. Resolve the deferred items (prediction horizon, Spark state approach). Optionally close TC-K05 once Spark runs.
