"""TC-API-06: the WebSocket bridge, driven by rows inserted into the scratch database."""

from __future__ import annotations

import time

import pytest

from tests.api.conftest import DownSource
from tests.api.seed import alert, leg_stop_ids, passenger, prediction, put, state, telemetry

A, B = "BMTC_R9_01", "BMTC_R9_02"
WAIT_SEC = 5.0


@pytest.fixture
def stops(db, gtfs_loaded):
    return leg_stop_ids(db)


def next_frame(ws, wanted: str, timeout: float = WAIT_SEC) -> dict:
    """Read frames until one of type `wanted` arrives (STATUS heartbeats may come in between)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        message = ws.receive_json()
        if message["type"] == wanted:
            return message
    raise AssertionError(f"no {wanted} frame within {timeout} s")


def test_a_new_client_gets_a_snapshot_of_the_whole_fleet_and_the_latest_alerts(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100), telemetry(stops, B, 6, 100)])
    put(db, "alerts", [alert(1, 100, stop_id=stops[2])])
    with client.websocket_connect("/ws/live") as ws:
        first = ws.receive_json()
        assert first["v"] == 1 and first["type"] == "SNAPSHOT"
        # the poller may not have finished its first read when the client arrived: then the buses follow as an update
        buses = {b["vehicle_id"] for b in first["data"]["buses"]}
        while buses != {A, B}:
            buses |= {b["vehicle_id"] for b in next_frame(ws, "FLEET_UPDATE")["data"]["buses"]}
    assert first["data"]["status"]["db"] == "up"


def test_a_new_row_in_the_database_reaches_the_client_within_two_seconds(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100)])
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        next_frame(ws, "FLEET_UPDATE")  # the first poll delivers the bus
        started = time.monotonic()
        put(db, "vehicle_telemetry", [telemetry(stops, A, 6, 105)])
        update = next_frame(ws, "FLEET_UPDATE", timeout=2.0)
        assert time.monotonic() - started < 2.0
    assert update["data"]["buses"][0]["stop_sequence"] == 6 and update["data"]["removed"] == []


def test_only_changed_buses_are_sent(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100), telemetry(stops, B, 5, 100)])
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        next_frame(ws, "FLEET_UPDATE")
        put(db, "vehicle_telemetry", [telemetry(stops, A, 6, 105)])
        update = next_frame(ws, "FLEET_UPDATE")
    assert [b["vehicle_id"] for b in update["data"]["buses"]] == [A]


def test_a_forecast_arrives_inside_the_bus_update(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100)])
    put(db, "occupancy_state", [state(stops, A, 5, 95, 30)])
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        next_frame(ws, "FLEET_UPDATE")
        put(db, "predictions", [prediction(stops, A, 5, 95, 71.0)])
        update = next_frame(ws, "FLEET_UPDATE")
    assert update["data"]["buses"][0]["predicted_occupancy_pct"] == 71.0


def test_a_new_alert_is_sent_exactly_once(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100)])
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        next_frame(ws, "FLEET_UPDATE")
        put(db, "alerts", [alert(7, 110, stop_id=stops[4])])
        first = next_frame(ws, "NEW_ALERT")
        assert first["data"]["alert_id"] == f"alert_{7:016x}" and first["data"]["stop_name"]
        # keep reading for a while: a repeat of the same alert would show up here
        deadline = time.monotonic() + 1.0
        seen = []
        while time.monotonic() < deadline:
            message = ws.receive_json()
            seen.append(message["type"])
    assert "NEW_ALERT" not in seen and "STATUS" in seen  # no repeat; the heartbeat keeps coming


def test_alerts_that_existed_before_connecting_are_not_replayed_as_new(client, db, stops):
    put(db, "alerts", [alert(1, 100, stop_id=stops[2])])
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100)])
    time.sleep(0.5)  # let the poller (every 0.1 s here) read the new rows; a client arriving sooner would get the alert as NEW_ALERT, not lose it
    with client.websocket_connect("/ws/live") as ws:
        snapshot = ws.receive_json()
        deadline = time.monotonic() + 1.0
        types = []
        while time.monotonic() < deadline:
            types.append(ws.receive_json()["type"])
    assert [a["alert_id"] for a in snapshot["data"]["alerts"]] == [f"alert_{1:016x}"] and "NEW_ALERT" not in types


def test_status_heartbeat_reports_how_many_buses_and_how_old_the_data_is(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100)])
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        status = next_frame(ws, "STATUS")
        while status["data"]["buses_reporting"] == 0:  # a heartbeat from a poll that ran before the seed row was committed
            status = next_frame(ws, "STATUS")
    assert status["data"]["db"] == "up" and status["data"]["buses_reporting"] == 1
    assert status["data"]["latest_event_time"].startswith("2026-11-09T08:01:40") and status["data"]["data_age_sec"] >= 0


def test_one_dropped_client_does_not_stop_the_others(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, A, 5, 100)])
    with client.websocket_connect("/ws/live") as healthy:
        healthy.receive_json()
        next_frame(healthy, "FLEET_UPDATE")
        with client.websocket_connect("/ws/live") as doomed:
            doomed.receive_json()
        # `doomed` is closed now; the next update must still reach `healthy`
        put(db, "vehicle_telemetry", [telemetry(stops, A, 6, 105)])
        assert next_frame(healthy, "FLEET_UPDATE")["data"]["buses"][0]["stop_sequence"] == 6


def test_a_foreign_origin_is_refused_but_the_dashboard_origin_is_accepted(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/live", headers={"origin": "http://evil.example"}):
            pass
    with client.websocket_connect("/ws/live", headers={"origin": "http://localhost:3000"}) as ws:
        assert ws.receive_json()["type"] == "SNAPSHOT"


def test_database_down_keeps_the_socket_open_and_says_so(client_factory):
    client = client_factory(DownSource())
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        status = next_frame(ws, "STATUS")
    assert status["data"]["db"] == "down" and status["data"]["buses_reporting"] == 0
