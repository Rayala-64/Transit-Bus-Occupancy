"""TC-API-02 to TC-API-05: fleet snapshot, one bus, alerts, route analytics and the From/To trip view.

Buses here are BMTC_R9_nn (the simulator never makes those), on the real V-335E leg so stop names come from the GTFS join.
"""

from __future__ import annotations

import pytest

from tests.api.seed import alert, leg_stop_ids, passenger, prediction, put, state, telemetry, window

A, B, C = "BMTC_R9_01", "BMTC_R9_02", "BMTC_R9_03"


@pytest.fixture
def stops(db, gtfs_loaded):
    return leg_stop_ids(db)


def by_id(buses: list[dict]) -> dict[str, dict]:
    return {b["vehicle_id"]: b for b in buses}


# ---------------------------------------------------------------- /api/fleet/live
def test_fleet_is_empty_not_an_error_when_no_bus_has_reported(client):
    assert client.get("/api/fleet/live").json() == []


def test_fleet_returns_the_newest_row_of_each_bus(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 3, 100), telemetry(stops, A, 4, 200), telemetry(stops, B, 7, 190)])
    buses = by_id(client.get("/api/fleet/live").json())
    assert set(buses) == {A, B}
    assert buses[A]["stop_sequence"] == 4 and buses[A]["telemetry_time"].startswith("2026-11-09T08:03:20")
    assert buses[B]["stop_sequence"] == 7
    assert buses[A]["current_stop_name"] and buses[A]["next_stop_name"] and buses[A]["route_name"] == "V-335E"


def test_a_bus_without_passenger_data_has_empty_occupancy_and_prediction(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 1, 100)])
    bus = client.get("/api/fleet/live").json()[0]
    assert bus["occupancy_pct"] is None and bus["crowding_level"] is None and bus["capacity"] is None
    assert bus["predicted_occupancy_pct"] is None and bus["predicted_next_stop_name"] is None


def test_occupancy_forecast_and_capacity_are_attached(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 400)])
    put(db, "passenger_flow", [passenger(stops, A, 5, 390, occupancy=51)])
    put(db, "occupancy_state", [state(stops, A, 5, 390, occupancy=51)])
    put(db, "predictions", [prediction(stops, A, 5, 390, 62.5)])
    bus = client.get("/api/fleet/live").json()[0]
    assert bus["current_occupancy"] == 51 and bus["capacity"] == 60 and bus["occupancy_pct"] == 85.0
    assert bus["crowding_level"] == "HIGH"
    assert bus["predicted_occupancy_pct"] == 62.5 and bus["predicted_crowding_level"] == "MODERATE"
    assert bus["predicted_next_stop_id"] == stops[5] and bus["predicted_next_stop_name"]


def test_an_old_forecast_is_not_shown_for_a_later_stop(client, db, stops):
    """The forecast belongs to the stop where it was made. If the bus has since reached a stop with no forecast
    (the one before the last stop has none), the old number must not be shown as if it were current."""
    put(db, "vehicle_telemetry", [telemetry(stops, A, 6, 500)])
    put(db, "occupancy_state", [state(stops, A, 5, 390, 30), state(stops, A, 6, 480, 31)])
    put(db, "predictions", [prediction(stops, A, 5, 390, 55.0)])  # made at stop 5; the bus is now at stop 6
    bus = client.get("/api/fleet/live").json()[0]
    assert bus["occupancy_pct"] == pytest.approx(51.7) and bus["predicted_occupancy_pct"] is None


def test_route_filter_and_silent_buses(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 4000), telemetry(stops, B, 5, 100),  # B silent for over 15 minutes
                                  telemetry(stops, C, 5, 4000, route="1066")])
    assert set(by_id(client.get("/api/fleet/live").json())) == {A, C}  # B left the live list
    assert [b["vehicle_id"] for b in client.get("/api/fleet/live", params={"route_id": "1066"}).json()] == [C]


# ---------------------------------------------------------------- /api/vehicles/{id}
def test_unknown_bus_is_404_and_a_malformed_id_is_422(client):
    assert client.get("/api/vehicles/BMTC_R1_07").status_code == 404
    assert client.get("/api/vehicles/not-a-bus").status_code == 422


def test_vehicle_history_is_oldest_first_and_limited_to_15_stops(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 20, 3000)])
    put(db, "occupancy_state", [state(stops, A, n, 120 * n, occupancy=n) for n in range(1, 21)])
    put(db, "predictions", [prediction(stops, A, n, 120 * n, 40.0 + n) for n in range(1, 20)])
    body = client.get(f"/api/vehicles/{A}").json()
    history = body["occupancy_history"]
    assert len(history) == 15 and [p["stop_sequence"] for p in history] == list(range(6, 21))
    assert history[0]["stop_name"] and history[-1]["current_occupancy"] == 20
    assert len(body["prediction_history"]) == 15 and body["prediction_history"][-1]["predicted_next_stop_name"]
    assert body["bus"]["vehicle_id"] == A


def test_vehicle_detail_works_even_when_the_bus_has_been_silent_for_hours(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100), telemetry(stops, B, 5, 90000)])  # B is 25 h later
    assert client.get(f"/api/vehicles/{A}").status_code == 200  # no time window for a single bus


# ---------------------------------------------------------------- /api/alerts
def test_alerts_are_newest_first_with_names_and_respect_limit_and_route(client, db, stops):
    put(db, "alerts", [alert(1, 100, stop_id=stops[3]), alert(2, 300, stop_id=stops[4]), alert(3, 200, route="1066")])
    body = client.get("/api/alerts").json()
    assert [a["alert_id"] for a in body] == [f"alert_{n:016x}" for n in (2, 3, 1)]
    assert body[0]["stop_name"] and body[0]["route_name"] == "V-335E" and body[0]["severity"] == "HIGH"
    assert len(client.get("/api/alerts", params={"limit": 1}).json()) == 1
    assert [a["route_id"] for a in client.get("/api/alerts", params={"route_id": "1066"}).json()] == ["1066"]
    assert client.get("/api/alerts", params={"limit": 0}).status_code == 422
    assert client.get("/api/alerts", params={"limit": 500}).status_code == 422


def test_alerts_empty_list_when_none(client):
    assert client.get("/api/alerts").json() == []


# ---------------------------------------------------------------- /api/routes/{id}/analytics
def test_route_analytics_returns_recent_windows_oldest_first_and_the_routes_buses(client, db, stops):
    put(db, "window_aggregate", [window("1097", m, 20.0 + m) for m in (0, 5, 10, 15)] + [window("1066", 0, 99.0)])
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 600)])
    body = client.get("/api/routes/1097/analytics", params={"windows": 3}).json()
    assert [w["avg_occupancy_pct"] for w in body["windows"]] == [25.0, 30.0, 35.0]
    assert body["route_name"] == "V-335E" and [b["vehicle_id"] for b in body["buses"]] == [A]


def test_route_analytics_unknown_route_is_404(client):
    assert client.get("/api/routes/9999/analytics").status_code == 404


# ---------------------------------------------------------------- /api/trip
def trip(client, **overrides):
    params = {"route_id": "1097", "direction_id": 0, "from_seq": 10, "to_seq": 20} | overrides
    return client.get("/api/trip", params=params)


def test_trip_lists_buses_on_the_leg_and_the_nearest_approaching_ones(client, db, stops):
    put(db, "vehicle_telemetry", [
        telemetry(stops, "BMTC_R9_01", 12, 500), telemetry(stops, "BMTC_R9_02", 20, 500),  # on the leg (20 = the To stop)
        telemetry(stops, "BMTC_R9_03", 9, 500), telemetry(stops, "BMTC_R9_04", 3, 500),  # approaching: 1 and 7 stops away
        telemetry(stops, "BMTC_R9_05", 8, 500), telemetry(stops, "BMTC_R9_06", 1, 500),  # approaching too: only 3 are listed
        telemetry(stops, "BMTC_R9_07", 21, 500),  # already past the To stop
        telemetry(stops, "BMTC_R9_08", 15, 500, direction=1),  # other direction
        telemetry(stops, "BMTC_R9_09", 14, 500, status="COMPLETED")])  # finished its leg
    body = trip(client).json()
    assert [s["sequence"] for s in body["stops"]] == list(range(10, 21)) and body["headsign"]
    assert [b["vehicle_id"] for b in body["buses_on_leg"]] == ["BMTC_R9_01", "BMTC_R9_02"]
    assert [(a["bus"]["vehicle_id"], a["stops_away"]) for a in body["approaching"]] == [
        ("BMTC_R9_03", 1), ("BMTC_R9_05", 2), ("BMTC_R9_04", 7)]


def test_boarding_bus_is_not_already_ahead(client, db, stops):
    put(db, "vehicle_telemetry", [
        telemetry(stops, "BMTC_R9_01", 10, 500, status="AT_STOP"),
        telemetry(stops, "BMTC_R9_02", 10, 500, status="IN_TRANSIT"),
    ])
    body = trip(client).json()
    assert [b["vehicle_id"] for b in body["buses_on_leg"]] == ["BMTC_R9_02"]
    assert len(body["approaching"]) == 1
    option = body["approaching"][0]
    assert option["bus"]["vehicle_id"] == "BMTC_R9_01"
    assert option["boarding_status"] == "boarding" and option["eta_minutes"] == 0


def test_trip_with_no_buses_is_an_empty_but_valid_answer(client, stops):
    body = trip(client).json()
    assert body["buses_on_leg"] == [] and body["approaching"] == [] and len(body["stops"]) == 11


@pytest.mark.parametrize("override, status", [
    ({"from_seq": 20, "to_seq": 10}, 422), ({"from_seq": 10, "to_seq": 10}, 422), ({"to_seq": 47}, 422),
    ({"from_seq": 0}, 422), ({"direction_id": 2}, 422), ({"route_id": "9999"}, 404)])
def test_trip_rejects_bad_requests(client, stops, override, status):
    assert trip(client, **override).status_code == status
