# Real-Time Public Transport Occupancy Prediction (BMTC Bengaluru)

An academic prototype: a simulator built on the BMTC GTFS feed streams bus positions and passenger
counts into Kafka, for later stages (Spark, LightGBM, TimescaleDB, FastAPI, Next.js, LangGraph).

**Current scope: Phase 1 (GTFS and simulation, done) and Phase 2 (Kafka streaming).**
Project rules: [CLAUDE.md](CLAUDE.md). Progress and open issues:
[docs/development/development_status.md](docs/development/development_status.md).
Specs: [Master PRD](docs/master_prd_transit_occupancy_agentic_intelligence.md),
[Phase 1](docs/phase_1_prd_gtfs_simulation.md), [Phase 2](docs/phase_2_prd_apache_kafka_event_streaming.md).

## Set up

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

The GTFS feed (about 200 MB, not stored in git) goes in `data/gtfs_raw/`; then build the reference tables:

```
.venv\Scripts\python -m simulator.gtfs_loader
```

## Run the simulator

```
.venv\Scripts\python -m simulator.controller --dry-run --hours 1 --no-wait     # print events
```

## Run with Kafka (Phase 2)

Start Docker Desktop first.

```
docker compose up -d                                   # one Kafka broker (KRaft)
.venv\Scripts\python -m infra.kafka.create_topics      # the 5 topics (safe to repeat)
.venv\Scripts\python -m simulator.controller --publish --hours 0.5 --no-wait
.venv\Scripts\python -m simulator.controller --publish --defects --hours 0.5 --no-wait   # duplicates + late events
```

Consumer-group demo (open 3 terminals, run one command in each, then press Ctrl+C in one):

```
.venv\Scripts\python -m tools.demo_consumer_group --name c1
```

Look at the broker with its own tools (in Git Bash add `MSYS_NO_PATHCONV=1` first; PowerShell needs nothing):

```
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --describe
docker compose exec kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group spark-occupancy-demo
```

Stop: `docker compose down` (keeps the data) or `docker compose down -v` (wipes it).

Optional Spark check (large download, needs Java 17+):

```
.venv\Scripts\python -m pip install -r requirements-spark.txt
.venv\Scripts\python -m tools.spark_readiness_check
```

## Database (Phase 3)

TimescaleDB stores the pipeline output. The password lives in a gitignored `.env` file, never in code.

```
copy .env.example .env                              # then open .env and choose a password
docker compose up -d timescaledb                    # starts the database (Kafka is not touched)
.venv\Scripts\python -m db.apply_schema             # creates the tables; safe to repeat
```

If you change the password in `.env` after the database was first created, it will not change inside the
database. Run `docker compose down -v` (this also deletes Kafka's data) or change it with `ALTER USER`.

## Spark (Phase 3, runs in Docker)

Spark runs in a Linux container, so Windows needs no `winutils.exe`. The container reaches Kafka at `kafka:29092`
and the database at `timescaledb:5432` (set in `docker-compose.yml`). Your project folder is mounted inside it, so code
changes need no rebuild.

```
docker compose up -d                                   # Kafka + TimescaleDB must be running
docker compose build spark                             # once; about 10 minutes and 1.9 GB (it downloads PySpark and Java)
docker compose run --rm spark python -m tools.spark_readiness_check    # PASS = Spark reads Kafka (closes TC-K05)
```

The first Spark run also downloads the Kafka connector from Maven (internet needed, about a minute); it is cached in a
Docker volume afterwards. Spark is not started by `docker compose up`; you start it only when you need it.

## Run the streaming job (Phase 3)

Needs Kafka, TimescaleDB with the tables created and the GTFS reference loaded, and the Spark image. The job stores raw events, bus occupancy states and next-stop predictions in TimescaleDB, and publishes the states and predictions to the Kafka topics `occupancy-state` and `predictions`, raises an overcrowding alert (table and topic `alerts`) when a bus reaches 85 %, and keeps 5-minute route summaries in `window_aggregate`. Bad messages go to `data/quarantine/invalid_events/`.

```
docker compose up -d
.venv\Scripts\python -m db.apply_schema                  # once: tables
.venv\Scripts\python -m db.gtfs_reference                # once: routes, stops and next-stop lookup (safe to repeat)
.venv\Scripts\python -m simulator.controller --publish --defects --hours 0.5 --no-wait     # put events in Kafka
docker compose run --rm spark python -m streaming.spark_streaming_job --available-now      # process them, then stop
docker compose run --rm spark python -m streaming.spark_streaming_job                       # or: keep running (Ctrl+C to stop)
```

Spark remembers how far it read in `checkpoints/`. If you reset the Kafka topics, or the job's code changes shape,
delete the `checkpoints/` folder first, or Spark will refuse to resume.

## Start the pipeline from a clean slate (DELETES data)

Do this before a demo, or when Spark refuses to resume (for example after the topics were deleted or the job changed).
It removes the contents of the two input topics, the four output tables and Spark's progress. It keeps the GTFS
reference tables and the trained model.

```
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic vehicle-telemetry
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic passenger-flow
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic occupancy-state
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic predictions
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic alerts
.venv\Scripts\python -m infra.kafka.create_topics                       # re-creates the deleted topics
docker compose exec timescaledb psql -U bmtc -d bmtc -c "TRUNCATE vehicle_telemetry, passenger_flow, occupancy_state, predictions, alerts, window_aggregate"
rmdir /s /q checkpoints data\quarantine                                   # Spark's progress and the bad-message log
```

In Git Bash put `MSYS_NO_PATHCONV=1` in front of the `docker compose exec kafka` lines. If you changed `POSTGRES_USER` or
`POSTGRES_DB` in `.env`, use those names instead of `bmtc`.

## Train the occupancy model (Phase 3)

No Kafka, database or Spark needed. The trained model is already in `ml/models/`; re-run only to reproduce it.

```
.venv\Scripts\python -m ml.generate_training_data     # about 1 minute: 7 simulated days -> data/ml/training_examples.csv
.venv\Scripts\python -m ml.train_lightgbm             # about 5 seconds: trains, compares with two baselines, prints TC-S03 PASS/FAIL
```

## Tests

```
.venv\Scripts\python -m pytest -q                 # everything; Kafka and database tests are SKIPPED if the service is not running
.venv\Scripts\python -m pytest -q -m kafka        # only the broker tests (broker must be running)
.venv\Scripts\python -m pytest -q -m db           # only the database tests (TimescaleDB must be running)
.venv\Scripts\python -m pytest -q -m "not spark" # everything except the slow Docker/Spark tests (about 1.5 minutes)
.venv\Scripts\python -m pytest -q tests/spark    # the Spark job tests (about 5.5 minutes; need Docker, Kafka, TimescaleDB)
```

## Data and licence

Routes, stops and timetables come from the unofficial community GTFS feed
[Vonter/bmtc-gtfs](https://github.com/Vonter/bmtc-gtfs) (built from the Namma BMTC app), licensed ODbL 1.0.
Please credit it in any report. Speed, demand, dwell and delay parameters are synthetic assumptions, not measured BMTC data.
