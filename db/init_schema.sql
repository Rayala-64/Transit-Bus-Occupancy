-- TimescaleDB schema for Phase 3 (Phase 3 PRD section 4, with amendments C4, C5, C6 and D4).
-- Safe to run many times:  python -m db.apply_schema
--
-- Rules that keep writes idempotent (a replayed Spark batch must not create new rows):
--   * every table has a UNIQUE key, and the writer uses INSERT ... ON CONFLICT DO UPDATE;
--   * a hypertable's unique key must include its time column (TimescaleDB rule);
--   * time columns hold the EVENT time, never the wall clock.

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ---------------------------------------------------------------- reference tables (GTFS)

CREATE TABLE IF NOT EXISTS gtfs_routes (
    route_id          TEXT PRIMARY KEY,
    route_short_name  TEXT NOT NULL,
    route_long_name   TEXT
);

CREATE TABLE IF NOT EXISTS gtfs_stops (
    stop_id    TEXT PRIMARY KEY,
    stop_name  TEXT NOT NULL,
    stop_lat   DOUBLE PRECISION NOT NULL,
    stop_lon   DOUBLE PRECISION NOT NULL
);

-- direction_id is part of the key: each route has an UP and a DOWN leg (amendment C4).
CREATE TABLE IF NOT EXISTS gtfs_route_stops (
    route_id       TEXT NOT NULL,
    direction_id   SMALLINT NOT NULL CHECK (direction_id IN (0, 1)),
    stop_sequence  INTEGER NOT NULL CHECK (stop_sequence >= 1),
    stop_id        TEXT NOT NULL,
    cum_dist_m     DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (route_id, direction_id, stop_sequence)
);

CREATE TABLE IF NOT EXISTS gtfs_shapes (
    shape_id      TEXT NOT NULL,
    shape_pt_seq  INTEGER NOT NULL,
    lat           DOUBLE PRECISION NOT NULL,
    lon           DOUBLE PRECISION NOT NULL,
    cum_dist_m    DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (shape_id, shape_pt_seq)
);

-- Which polyline belongs to which leg (Phase 4 amendment A2). shape_id spelling differs between legs
-- ("V-335E UP" / "335-E DOWN"), so the link comes from trips.csv, never from building the name.
CREATE TABLE IF NOT EXISTS gtfs_route_shapes (
    route_id      TEXT NOT NULL,
    direction_id  SMALLINT NOT NULL CHECK (direction_id IN (0, 1)),
    shape_id      TEXT NOT NULL,
    headsign      TEXT,
    PRIMARY KEY (route_id, direction_id)
);

-- ---------------------------------------------------------------- time-series tables (hypertables)

CREATE TABLE IF NOT EXISTS vehicle_telemetry (
    event_timestamp  TIMESTAMPTZ NOT NULL,
    event_id         TEXT NOT NULL,
    vehicle_id       TEXT NOT NULL,
    vehicle_name     TEXT,
    route_id         TEXT NOT NULL,
    trip_id          TEXT NOT NULL,
    direction_id     SMALLINT NOT NULL CHECK (direction_id IN (0, 1)),
    stop_sequence    INTEGER NOT NULL,
    latitude         DOUBLE PRECISION NOT NULL,
    longitude        DOUBLE PRECISION NOT NULL,
    speed_kmph       DOUBLE PRECISION NOT NULL,
    current_stop_id  TEXT NOT NULL,
    next_stop_id     TEXT,                       -- NULL at the last stop of a leg
    delay_sec        INTEGER NOT NULL,
    vehicle_status   TEXT NOT NULL CHECK (vehicle_status IN ('IN_TRANSIT', 'AT_STOP', 'COMPLETED')),
    ingested_at      TIMESTAMPTZ NOT NULL,
    UNIQUE (vehicle_id, event_timestamp)
);
SELECT create_hypertable('vehicle_telemetry', 'event_timestamp', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS passenger_flow (
    event_timestamp     TIMESTAMPTZ NOT NULL,
    event_id            TEXT NOT NULL,
    vehicle_id          TEXT NOT NULL,
    route_id            TEXT NOT NULL,
    trip_id             TEXT NOT NULL,
    direction_id        SMALLINT NOT NULL CHECK (direction_id IN (0, 1)),
    stop_id             TEXT NOT NULL,
    stop_sequence       INTEGER NOT NULL,
    boarding_count      INTEGER NOT NULL CHECK (boarding_count >= 0),
    alighting_count     INTEGER NOT NULL CHECK (alighting_count >= 0),
    previous_occupancy  INTEGER NOT NULL CHECK (previous_occupancy >= 0),
    current_occupancy   INTEGER NOT NULL CHECK (current_occupancy >= 0),
    total_capacity      INTEGER NOT NULL CHECK (total_capacity > 0),
    ingested_at         TIMESTAMPTZ NOT NULL,
    UNIQUE (vehicle_id, event_timestamp)
);
SELECT create_hypertable('passenger_flow', 'event_timestamp', if_not_exists => TRUE);

-- Latest state per bus after each stop (3 crowding levels, decision D4).
CREATE TABLE IF NOT EXISTS occupancy_state (
    event_timestamp    TIMESTAMPTZ NOT NULL,
    vehicle_id         TEXT NOT NULL,
    route_id           TEXT NOT NULL,
    direction_id       SMALLINT NOT NULL CHECK (direction_id IN (0, 1)),
    stop_id            TEXT NOT NULL,
    stop_sequence      INTEGER NOT NULL,
    current_occupancy  INTEGER NOT NULL CHECK (current_occupancy >= 0),
    occupancy_pct      DOUBLE PRECISION NOT NULL,
    crowding_level     TEXT NOT NULL CHECK (crowding_level IN ('LOW', 'MODERATE', 'HIGH')),
    headway_sec        DOUBLE PRECISION,         -- NULL when no earlier bus is known (amendment C11)
    delay_sec          INTEGER,                  -- NULL: passenger events carry no delay
    UNIQUE (vehicle_id, event_timestamp)
);
SELECT create_hypertable('occupancy_state', 'event_timestamp', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS window_aggregate (
    window_start       TIMESTAMPTZ NOT NULL,
    window_end         TIMESTAMPTZ NOT NULL,
    route_id           TEXT NOT NULL,
    avg_occupancy_pct  DOUBLE PRECISION NOT NULL,
    total_boardings    INTEGER NOT NULL,
    total_alightings   INTEGER NOT NULL,
    max_delay_sec      INTEGER,                  -- optional follow-up (amendment C17)
    UNIQUE (route_id, window_start, window_end)
);
SELECT create_hypertable('window_aggregate', 'window_start', if_not_exists => TRUE);

-- prediction_time is the EVENT time of the stop that triggered the prediction (amendment C6).
CREATE TABLE IF NOT EXISTS predictions (
    prediction_time           TIMESTAMPTZ NOT NULL,
    vehicle_id                TEXT NOT NULL,
    route_id                  TEXT NOT NULL,
    direction_id              SMALLINT NOT NULL CHECK (direction_id IN (0, 1)),
    current_stop_id           TEXT NOT NULL,
    predicted_next_stop_id    TEXT NOT NULL,
    predicted_occupancy_pct   DOUBLE PRECISION NOT NULL CHECK (predicted_occupancy_pct BETWEEN 0 AND 100),
    predicted_crowding_level  TEXT NOT NULL CHECK (predicted_crowding_level IN ('LOW', 'MODERATE', 'HIGH')),
    model_version             TEXT NOT NULL,
    UNIQUE (vehicle_id, prediction_time)
);
SELECT create_hypertable('predictions', 'prediction_time', if_not_exists => TRUE);

-- The key is (alert_id, created_at): TimescaleDB needs the time column in every unique key
-- (amendment C5). alert_id is a hash of vehicle + event + type and created_at is the event time,
-- so a replayed batch produces exactly the same key (amendment C6).
CREATE TABLE IF NOT EXISTS alerts (
    created_at               TIMESTAMPTZ NOT NULL,
    alert_id                 TEXT NOT NULL,
    route_id                 TEXT NOT NULL,
    vehicle_id               TEXT NOT NULL,
    stop_id                  TEXT NOT NULL,
    alert_type               TEXT NOT NULL,
    severity                 TEXT NOT NULL,
    occupancy_pct            DOUBLE PRECISION NOT NULL,
    predicted_occupancy_pct  DOUBLE PRECISION,
    message                  TEXT NOT NULL,
    UNIQUE (alert_id, created_at)
);
SELECT create_hypertable('alerts', 'created_at', if_not_exists => TRUE);

-- ---------------------------------------------------------------- indexes for the dashboard and agent
-- "Latest row per bus" (PRD idx_occ_vehicle_time) is already served by the UNIQUE
-- (vehicle_id, event_timestamp) index, which PostgreSQL can scan backwards, so it is not repeated.
CREATE INDEX IF NOT EXISTS idx_pred_route_time ON predictions (route_id, prediction_time DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_route_time ON alerts (route_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_occ_route_time ON occupancy_state (route_id, event_timestamp DESC);

-- ---------------------------------------------------------------- audit log written by the API (Phase 5)
-- Every decision an operator takes on an action proposed by the AI assistant. Plain table, not a hypertable:
-- a few rows per demo. It is the ONLY table the API writes (everything else is written by Spark).
CREATE TABLE IF NOT EXISTS operator_actions (
    action_id          BIGSERIAL PRIMARY KEY,
    decided_at         TIMESTAMPTZ NOT NULL DEFAULT now(),   -- wall clock: when the person clicked
    sim_time           TIMESTAMPTZ,                          -- the simulator's newest event time at that moment
    status             TEXT NOT NULL CHECK (status IN ('APPROVED', 'REJECTED')),
    action_type        TEXT NOT NULL CHECK (action_type IN ('DISPATCH_RESERVE_BUS', 'HOLD_AT_STOP_FOR_HEADWAY', 'SHORT_TURN_BUS')),
    route_id           TEXT NOT NULL,
    target_vehicle_id  TEXT,
    target_stop_id     TEXT,
    rationale          TEXT NOT NULL,
    thread_id          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_operator_actions_time ON operator_actions (decided_at DESC);
