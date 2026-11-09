# Development Status

_Last updated: 2026-11-09_

## Current Phase
Phase 1 in progress. Steps 1-4 done (config, event schemas, GTFS loader, route_manager, passenger_sim, vehicle_sim). Next: event_generator and controller.

## Completed
- PRD review and clarification (Batches 1 and 2).
- Approved amendments recorded in Phase 1 PRD §7, Phase 2 PRD §8, Master PRD §11.
- `simulator/route_manager.py` (distance -> lat/lon, stop bands) and `simulator/passenger_sim.py` (seeded Poisson boarding/alighting, capacity clamps). Alighting happens first, then boarding into the room left; last stop empties the bus.
- `simulator/vehicle_sim.py`: per-bus state machine (AT_STOP, IN_TRANSIT, COMPLETED layover), timetable-calibrated leg speeds, dwell, delay, staggered fleet (Phase 1 PRD A17-A23).
- Project scaffold: `.venv`, `requirements.txt`, `pytest.ini`, `.gitignore`, `config/sim_config.yaml`.
- `simulator/models/config.py` and `simulator/models/events.py` (telemetry and passenger-flow schemas).
- `simulator/gtfs_loader.py`, writing `data/gtfs_processed/` (routes, trips, stops, route_stop_visits, shapes, manifest).
- Step 0 findings: GTFS feed = unofficial community feed Vonter/bmtc-gtfs (from Namma BMTC app), downloaded to `data/gtfs_raw/` (~200 MB extracted). Has direction_id, shapes with shape_dist_traveled, stop_times with times. 4434 routes; 2343 have both directions with >=15 stops and shapes.
- Feed licence: ODbL 1.0 (attribution required; share-alike if an adapted database is published).
- Notes: real routes have 35-46 stops/direction, so the 15 stops must be sampled; open files with encoding="utf-8" (route names contain a special arrow char).

- Routes LOCKED (2026-11-08): V-335E (1097), 500-D (1066), V-500CA (1695). 15-stop limit removed: all stops per direction are used (Phase 1 PRD A5, A9–A12).
- Fleet estimate from GTFS (trips in progress at peak): V-335E 21, 500-D 43, V-500CA 32; avg one-way trip ~95–104 min. Simulation uses 10 buses/route (synthetic).

## In Progress
- Nothing mid-way. vehicle_sim is finished but not yet committed to git.

## Pending
- Phase 1: event_generator, controller, calibration tool, tests.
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
- Warm-up: staggering means only 6 of 30 buses run at the start; all 30 are out about 3 hours later. Decide in the controller step (recommended: silent warm-up before start_time).
- Occupancy not calibrated yet: with lambda_base 3.0, a 24 h run gave peak 69.1% (target 56.4), off-peak 41.0% (target 19.5), >=85% share 15.2% (target 3.5). TC-10 needs tools/calibrate_demand.py.
- Delay spread: end-of-leg delay mean +2.2 min, std 5.1 min, 5th-95th percentile -3.9 to +11.9, worst +26.3 min (1 of 394 legs, V-500CA evening peak; cause not traced).
- Terminals: up to 202 m position jump between legs (V-335E, Kadugodi), because the two directions' first and last stops differ.

## Environment (verified)
Python 3.12.10, Docker 29.0.1, Java 17, Git 2.51. Run everything with `.venv\Scripts\python`.

## Latest Test Results
2026-11-09: `pytest` 136 passed. TC-01, TC-02, TC-03, TC-04, TC-06, TC-07, TC-08, TC-09 pass. TC-05, TC-10, TC-11 need later modules. Journey time vs timetable on the 6 legs: off-peak within 1 min; peak 13-15% longer than off-peak.

## Next Recommended Task
`simulator/event_generator.py` (Pydantic events, defects), `controller.py`, then `tools/calibrate_demand.py`.
