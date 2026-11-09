# Development Status

_Last updated: 2026-11-09_

## Current Phase
Phase 1 in progress. Phase 1 is COMPLETE (TC-01 to TC-11 all have passing tests; one reported gap, see Open Issues). Next: Phase 2 (Kafka).

## Completed
- PRD review and clarification (Batches 1 and 2).
- Approved amendments recorded in Phase 1 PRD §7, Phase 2 PRD §8, Master PRD §11.
- `simulator/route_manager.py` (distance -> lat/lon, stop bands) and `simulator/passenger_sim.py` (seeded Poisson boarding/alighting, capacity clamps). Alighting happens first, then boarding into the room left; last stop empties the bus.
- `simulator/vehicle_sim.py`: per-bus state machine (AT_STOP, IN_TRANSIT, COMPLETED layover), timetable-calibrated leg speeds, dwell, delay, staggered fleet (Phase 1 PRD A17-A23).
- `simulator/event_generator.py` (validated events, repeatable IDs, defect injection) and `simulator/controller.py` (warm-up, start/stop/pause/resume/reset/speed, console dry run; run with `python -m simulator.controller --dry-run --hours 1 --no-wait`). Phase 1 PRD A24-A26.
- `tools/calibrate_demand.py` (measure and tune demand; `python -m tools.calibrate_demand --tune --write`) and `Bus.advance()` fast path. Phase 1 PRD A27-A29. Demand now: lambda_base 2.52, off_peak_multiplier 0.026, alighting_rate 0.12; nominal_dwell_sec 18.
- Project scaffold: `.venv`, `requirements.txt`, `pytest.ini`, `.gitignore`, `config/sim_config.yaml`.
- `simulator/models/config.py` and `simulator/models/events.py` (telemetry and passenger-flow schemas).
- `simulator/gtfs_loader.py`, writing `data/gtfs_processed/` (routes, trips, stops, route_stop_visits, shapes, manifest).
- Step 0 findings: GTFS feed = unofficial community feed Vonter/bmtc-gtfs (from Namma BMTC app), downloaded to `data/gtfs_raw/` (~200 MB extracted). Has direction_id, shapes with shape_dist_traveled, stop_times with times. 4434 routes; 2343 have both directions with >=15 stops and shapes.
- Feed licence: ODbL 1.0 (attribution required; share-alike if an adapted database is published).
- Notes: real routes have 35-46 stops/direction, so the 15 stops must be sampled; open files with encoding="utf-8" (route names contain a special arrow char).

- Routes LOCKED (2026-11-08): V-335E (1097), 500-D (1066), V-500CA (1695). 15-stop limit removed: all stops per direction are used (Phase 1 PRD A5, A9–A12).
- Fleet estimate from GTFS (trips in progress at peak): V-335E 21, 500-D 43, V-500CA 32; avg one-way trip ~95–104 min. Simulation uses 10 buses/route (synthetic).

## In Progress
- Nothing mid-way. Calibration tool and its tests are finished but not yet committed to git.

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
- Crowded share: 10.1% of observations are >=85% full against a 3.5% target (limit 8.5%). TC-10 does not require it. Cause: approved stop-position multipliers fill buses at the origin. Decide whether to lower origin boarding or the 08-10 / 17-19:30 period multipliers (Phase 1 PRD A28).
- Night and midday demand is nearly zero (off_peak_multiplier 0.026, hourly occupancy about 1% outside the peak periods) because the off-peak target includes the busy 09-10 and 18-19:30 hours (Phase 1 PRD A27).
- Delay spread: end-of-leg delay mean +2.2 min, std 5.1 min, 5th-95th percentile -3.9 to +11.9, worst +26.3 min (1 of 394 legs, V-500CA evening peak; cause not traced).
- Terminals: up to 202 m position jump between legs (V-335E, Kadugodi), because the two directions' first and last stops differ.

## Environment (verified)
Python 3.12.10, Docker 29.0.1, Java 17, Git 2.51. Run everything with `.venv\Scripts\python`.

## Latest Test Results
2026-11-09: `pytest` 204 passed. All Phase 1 tests TC-01 to TC-11 pass (TC-10 for seeds 42, 7, 99, 2026). Measured: peak 56.4% (target 56.4), off-peak 19.8% (19.5), >=85% share 10.1% (3.5, reported only). Hourly occupancy peaks at 09:00 and 18:00. 24 h with defects: 5.04% duplicates, 3.01% late, 0.49% very late, no ID collisions. Journey time vs timetable: off-peak within 3%; peak 18-21% longer than off-peak.

## Next Recommended Task
Phase 2: docker-compose.yml (Kafka KRaft), infra/kafka/create_topics.py, simulator/kafka_publisher.py, consumer-group demo, Spark readiness check, tests TC-K01 to TC-K05. Also decide the open items in Open Issues (crowded share; the +24 min delay outlier).
