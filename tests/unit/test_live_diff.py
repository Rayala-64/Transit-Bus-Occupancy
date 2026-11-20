"""The pure parts of the live bridge: what changed between two polls, and which alerts are new (no database needed)."""

from __future__ import annotations

from backend.live import diff_fleet, fresh_alerts, frame


def bus(vehicle: str, pct: float | None = 10.0, lat: float = 12.9) -> dict:
    return {"vehicle_id": vehicle, "occupancy_pct": pct, "latitude": lat}


def test_first_poll_reports_every_bus_as_changed():
    changed, removed = diff_fleet({}, [bus("A"), bus("B")])
    assert [b["vehicle_id"] for b in changed] == ["A", "B"] and removed == []


def test_unchanged_buses_are_not_sent_again():
    previous = {"A": bus("A"), "B": bus("B")}
    changed, removed = diff_fleet(previous, [bus("A"), bus("B")])
    assert changed == [] and removed == []


def test_only_the_bus_that_moved_or_filled_up_is_sent():
    previous = {"A": bus("A"), "B": bus("B")}
    changed, _ = diff_fleet(previous, [bus("A", lat=12.95), bus("B"), ])
    assert [b["vehicle_id"] for b in changed] == ["A"]
    changed, _ = diff_fleet(previous, [bus("A"), bus("B", pct=60.0)])
    assert [b["vehicle_id"] for b in changed] == ["B"]


def test_a_bus_that_leaves_the_live_list_is_reported_removed():
    changed, removed = diff_fleet({"A": bus("A"), "B": bus("B")}, [bus("A")])
    assert changed == [] and removed == ["B"]


def test_a_returning_bus_counts_as_new():
    changed, removed = diff_fleet({"A": bus("A")}, [bus("A"), bus("B")])
    assert [b["vehicle_id"] for b in changed] == ["B"] and removed == []


def test_fresh_alerts_come_oldest_first_and_never_twice():
    newest_first = [{"alert_id": "c"}, {"alert_id": "b"}, {"alert_id": "a"}]
    assert [a["alert_id"] for a in fresh_alerts({"a"}, newest_first)] == ["b", "c"]
    assert fresh_alerts({"a", "b", "c"}, newest_first) == []
    assert fresh_alerts(set(), []) == []


def test_frames_carry_the_protocol_version():
    assert frame("STATUS", {"x": 1}) == {"v": 1, "type": "STATUS", "data": {"x": 1}}
