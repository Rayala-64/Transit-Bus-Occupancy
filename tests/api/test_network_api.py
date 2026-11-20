"""TC-API-01: the static network endpoints, plus health, errors and the agent placeholder."""

from __future__ import annotations

from math import cos, hypot, radians

from db.db_writer import upsert
from tests.db.conftest import T0


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Rough distance between two (lat, lon) points; good enough for 'is this near that'."""
    return hypot((a[0] - b[0]) * 111_320, (a[1] - b[1]) * 111_320 * cos(radians(a[0])))


def test_routes_returns_three_routes_with_two_directions_each(client):
    routes = client.get("/api/routes").json()
    assert len(routes) == 3
    assert sorted(r["short_name"] for r in routes) == ["500-D", "V-335E", "V-500CA"]
    for route in routes:
        assert sorted(d["direction_id"] for d in route["directions"]) == [0, 1]


def test_every_leg_has_36_to_46_stops_in_order_and_a_polyline(client):
    """Phase 4 amendment A1/A2: real legs are 36-46 stops (not 15), each with its own road polyline."""
    legs = [d for r in client.get("/api/routes").json() for d in r["directions"]]
    assert len(legs) == 6
    assert len({d["shape_id"] for d in legs}) == 6
    for leg in legs:
        assert 36 <= len(leg["stops"]) <= 46
        assert [s["sequence"] for s in leg["stops"]] == list(range(1, len(leg["stops"]) + 1))
        assert len(leg["polyline"]) > 200
        distances = [s["cum_dist_m"] for s in leg["stops"]]
        assert distances == sorted(distances)


def test_polyline_runs_from_the_first_stop_to_the_last_stop(client):
    """No straight jump across the map: the line starts and ends at the leg's terminals (within 500 m)."""
    for route in client.get("/api/routes").json():
        for leg in route["directions"]:
            first, last = leg["stops"][0], leg["stops"][-1]
            assert metres(tuple(leg["polyline"][0]), (first["lat"], first["lon"])) < 500
            assert metres(tuple(leg["polyline"][-1]), (last["lat"], last["lon"])) < 500


def test_stops_endpoint_lists_each_leg_without_geometry(client):
    legs = client.get("/api/stops").json()
    assert len(legs) == 6
    for leg in legs:
        assert {"route_id", "route_name", "direction_id", "headsign", "stops"} <= set(leg)
        assert set(leg["stops"][0]) == {"sequence", "stop_id", "name"}  # no lat/lon/polyline here
        assert leg["stops"][0]["sequence"] == 1


def test_health_reports_database_up_and_no_events_on_an_empty_database(client):
    body = client.get("/api/health").json()
    assert body == {"status": "ok", "db": "up", "latest_event_time": None}


def test_health_reports_the_newest_bus_event(client, db):
    upsert(db, "vehicle_telemetry", [{
        "event_timestamp": T0, "event_id": "evt_tel_0000000000000001", "vehicle_id": "BMTC_R1_01", "vehicle_name": None,
        "route_id": "1097", "trip_id": "4759", "direction_id": 0, "stop_sequence": 1, "latitude": 12.97, "longitude": 77.59,
        "speed_kmph": 20.0, "current_stop_id": "S1", "next_stop_id": "S2", "delay_sec": 0, "vehicle_status": "IN_TRANSIT",
        "ingested_at": T0}])
    assert client.get("/api/health").json()["latest_event_time"].startswith("2026-11-09T08:00:00")


def test_database_down_gives_503_for_data_but_health_still_answers(client_factory):
    from tests.api.conftest import DownSource

    client = client_factory(DownSource())
    assert client.get("/api/routes").status_code == 503
    assert client.get("/api/stops").json() == {"detail": "database unavailable"}
    assert client.get("/api/health").json() == {"status": "degraded", "db": "down", "latest_event_time": None}


def test_empty_reference_tables_give_a_clear_503_not_a_crash(client_factory):
    response = client_factory().get("/api/routes")  # GTFS was not loaded into the scratch schema
    assert response.status_code == 503 and "gtfs_reference" in response.json()["detail"]


def test_routes_recovers_after_the_database_comes_back(client_factory, db):
    """A failed first load is not cached: once the data is there, the same API instance serves it."""
    client = client_factory()
    assert client.get("/api/routes").status_code == 503
    from db.gtfs_reference import DEFAULT_PROCESSED_DIR, load_gtfs

    load_gtfs(db, DEFAULT_PROCESSED_DIR)
    assert client.get("/api/routes").status_code == 200


def test_agent_chat_without_a_configured_model_explains_how_to_set_it_up(client):
    """The API tests never use a real key (see conftest); the assistant's own behaviour is tested in tests/agent."""
    response = client.post("/api/agent/chat", json={"thread_id": "thread-net-001", "message": "hi", "role": "commuter"})
    assert response.status_code == 503 and "GOOGLE_API_KEY" in response.json()["detail"]


def test_cors_allows_the_dashboard_origin_only(client):
    ok = client.get("/api/health", headers={"Origin": "http://localhost:3000"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    other = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers
