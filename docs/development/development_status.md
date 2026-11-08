# Development Status

_Last updated: 2026-11-08_

## Current Phase
Phase 1 in progress. Steps 1-3 done (config, event schemas, GTFS loader, route_manager, passenger_sim). Next: vehicle_sim.

## Completed
- PRD review and clarification (Batches 1 and 2).
- Approved amendments recorded in Phase 1 PRD §7, Phase 2 PRD §8, Master PRD §11.
- `simulator/route_manager.py` (distance -> lat/lon, stop bands) and `simulator/passenger_sim.py` (seeded Poisson boarding/alighting, capacity clamps). Alighting happens first, then boarding into the room left; last stop empties the bus.
- Project scaffold: `.venv`, `requirements.txt`, `pytest.ini`, `.gitignore`, `config/sim_config.yaml`.
- `simulator/models/config.py` and `simulator/models/events.py` (telemetry and passenger-flow schemas).
- `simulator/gtfs_loader.py`, writing `data/gtfs_processed/` (routes, trips, stops, route_stop_visits, shapes, manifest).
- Step 0 findings: GTFS feed = unofficial community feed Vonter/bmtc-gtfs (from Namma BMTC app), downloaded to `data/gtfs_raw/` (~200 MB extracted). Has direction_id, shapes with shape_dist_traveled, stop_times with times. 4434 routes; 2343 have both directions with >=15 stops and shapes.
- Feed licence: ODbL 1.0 (attribution required; share-alike if an adapted database is published).
- Notes: real routes have 35-46 stops/direction, so the 15 stops must be sampled; open files with encoding="utf-8" (route names contain a special arrow char).

- Routes LOCKED (2026-11-08): V-335E (1097), 500-D (1066), V-500CA (1695). 15-stop limit removed: all stops per direction are used (Phase 1 PRD A5, A9–A12).
- Fleet estimate from GTFS (trips in progress at peak): V-335E 21, 500-D 43, V-500CA 32; avg one-way trip ~95–104 min. Simulation uses 10 buses/route (synthetic).

## In Progress
- Nothing mid-way. vehicle_sim needs the 4 open questions below; assumed 'all recommended' after user said 'yes continue' (bus on line at nearest point, GTFS timetable as delay baseline, follow GTFS direction 0, 2 min layover). Confirm before vehicle_sim.

## Pending
- Phase 1: vehicle_sim, event_generator, controller, calibration tool, tests.
- Phase 2: docker-compose (Kafka KRaft), create_topics, kafka_publisher, demo_consumer_group, spark_readiness_check, tests.

## Architectural Decisions
| Decision | Detail |
| :--- | :--- |
| Schemas | Phase 1 §5 is source of truth; `direction_id` added. |
| Kafka client | `confluent-kafka`, `partitioner='murmur2_random'`. |
| Routes | 3 fixed round-trip routes in config (not UI-selectable). |
| Layout | Project root = current folder; see Phase 1 PRD §7.5. |
| Groups | `spark-transit-pipeline`, `fastapi-live`, `spark-occupancy-demo`. |
| Synthetic values | Speed, demand, dwell and delay parameters are synthetic assumptions. |

## Open Issues
- Prediction horizon (next stop vs +5m) — deferred to Phase 3.
- LLM provider, Spark state approach — deferred to Phase 3.
- PRD §2.2 "snap bus to the stop coordinates" conflicts with TC-02 (<5 m from the line): 16.1% of stops are more than 5 m off the line (worst 84 m). Needs a decision before vehicle_sim.
- Delay baseline: the approved distance-based schedule assumed no usable timetable, but this feed has one (`scheduled_offset_sec` is stored). Needs a decision before vehicle_sim.
- Terminal layover length is not specified yet.
- GTFS direction 0 runs from Majestic on V-335E, so the starting terminal is the reverse of the example Whitefield -> Majestic.

## Environment (verified)
Python 3.12.10, Docker 29.0.1, Java 17, Git 2.51. Run everything with `.venv\Scripts\python`.

## Latest Test Results
2026-11-08: `pytest` 91 passed. TC-01, TC-02 (interpolation on line), TC-03, TC-04 (passenger level), TC-09 pass. TC-05 to TC-08, TC-10, TC-11 need later modules.

## Next Recommended Task
`simulator/vehicle_sim.py` (speed, dwell, delay, leg alternation).
