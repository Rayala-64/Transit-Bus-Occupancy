"""TC-AG-01: what each tool returns, on a seeded scratch database. Buses are BMTC_R9_nn on the real V-335E legs."""

from __future__ import annotations

import pytest

from backend.agent import service
from tests.api.seed import alert, passenger, prediction, put, state, telemetry

DOWN = 0  # direction id of V-335E towards Kadugodi


def seed_bus(db, stops, vehicle, seq, load, *, forecast=None, seconds=600, direction=DOWN, status="IN_TRANSIT", delay=30):
    put(db, "vehicle_telemetry", [telemetry(stops, vehicle, seq, seconds, direction=direction, status=status, delay=delay)])
    if load is not None:
        put(db, "passenger_flow", [passenger(stops, vehicle, seq, seconds - 5, load, direction=direction)])
        put(db, "occupancy_state", [state(stops, vehicle, seq, seconds - 5, load, direction=direction)])
    if forecast is not None:
        put(db, "predictions", [prediction(stops, vehicle, seq, seconds - 5, forecast, direction=direction)])


# ---------------------------------------------------------------- finding routes and stops by name
@pytest.mark.parametrize("text", ["V-335E", "v335e", "335E", "335-e", "1097", " v 335 e "])
def test_a_route_is_found_by_any_common_spelling(catalog, text):
    assert service.resolve_route(catalog, text).item.short_name == "V-335E"


def test_a_partial_route_name_that_fits_two_routes_is_ambiguous(catalog):
    match = service.resolve_route(catalog, "500")
    assert match.item is None and sorted(match.candidates) == ["500-D", "V-500CA"]


def test_an_unknown_route_lists_the_valid_ones(catalog):
    match = service.resolve_route(catalog, "999Z")
    assert match.item is None and sorted(match.suggestions) == ["500-D", "V-335E", "V-500CA"]


def test_an_exact_stop_name_wins_even_when_longer_names_contain_it(catalog):
    route = service.resolve_route(catalog, "V-335E").item
    assert service.resolve_stop(route, "DOMLUR").item == "Domlur"  # also "Domlur Flyover" exists, but the exact name is meant
    assert service.resolve_stop(route, "domlur flyover").item == "Domlur Flyover"
    assert service.resolve_stop(route, "Indiranagar").item is None  # no such stop in this feed (Phase 5 amendment P5)


def test_a_partial_name_that_fits_several_stops_returns_them_so_the_user_can_choose(catalog):
    route = service.resolve_route(catalog, "V-335E").item
    ambiguous = service.resolve_stop(route, "kadugodi")
    assert ambiguous.item is None and set(ambiguous.candidates) == {"Kadugodi Bridge", "Kadugodi Bus Station"}


def test_a_misspelt_stop_gets_close_suggestions(catalog):
    route = service.resolve_route(catalog, "V-335E").item
    match = service.resolve_stop(route, "Marathahali Brige")
    assert match.item is None and "Marathahalli Bridge" in match.suggestions


def test_the_direction_is_the_one_in_which_from_comes_before_to(catalog):
    route = service.resolve_route(catalog, "V-335E").item
    first, last = route.directions[0].stops[3].name, route.directions[0].stops[10].name
    direction, start, end = service.resolve_leg(route, first, last)
    assert direction.direction_id == route.directions[0].direction_id and start.sequence < end.sequence
    assert service.resolve_leg(route, "Nowhere", last) is None


# ---------------------------------------------------------------- route corridor
def test_corridor_info_describes_both_directions_and_counts_buses(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 5, 20)
    seed_bus(db, stops, "BMTC_R9_02", 9, 20, direction=1)
    info = service.route_corridor_info(database, catalog, "335E")
    assert info["ok"] and info["route"] == "V-335E" and info["buses_now"] == 2
    assert sorted(d["stops"] for d in info["directions"]) == [43, 46]


def test_corridor_with_two_stops_lists_the_stretch_and_its_buses(database, catalog, db, stops):
    route = catalog[1] if catalog[1].short_name == "V-335E" else next(r for r in catalog if r.short_name == "V-335E")
    names = [s.name for s in route.directions[0].stops]
    seed_bus(db, stops, "BMTC_R9_01", 8, 40)  # between stop 5 and 12
    seed_bus(db, stops, "BMTC_R9_02", 2, 10)  # still before
    info = service.route_corridor_info(database, catalog, "V-335E", names[4], names[11])
    assert info["ok"] and info["stops_between"] == 7 and info["heading_to"] == route.directions[0].headsign
    assert [b["vehicle_id"] for b in info["buses_on_stretch"]] == ["BMTC_R9_01"]


def test_corridor_rejects_a_trip_that_goes_backwards_on_every_direction_it_names(database, catalog):
    info = service.route_corridor_info(database, catalog, "V-335E", "Nowhere Stop", "Also Nowhere")
    assert info["ok"] is False and "suggestions" in info


def test_corridor_with_unknown_route_does_not_crash(database, catalog):
    info = service.route_corridor_info(database, catalog, "Route 42")
    assert info["ok"] is False and len(info["valid_routes"]) == 3


# ---------------------------------------------------------------- upcoming buses
def test_upcoming_buses_are_nearest_first_with_loads_and_a_deterministic_least_crowded(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 18, 53, forecast=91.0)  # 2 stops before stop 20: very full
    seed_bus(db, stops, "BMTC_R9_02", 10, 20, forecast=33.0)  # 10 before
    seed_bus(db, stops, "BMTC_R9_03", 25, 20)  # already past
    seed_bus(db, stops, "BMTC_R9_04", 12, 30, direction=1)  # other direction
    route = next(r for r in catalog if r.route_id == "1097")
    stop = route.directions[0].stops[19].name  # stop number 20
    out = service.upcoming_buses_at_stop(database, catalog, "V-335E", stop)
    assert out["ok"]
    towards = next(d for d in out["directions"] if d["stop_number_in_route"] == 20 and d["heading_to"] == route.directions[0].headsign)
    assert [(b["vehicle_id"], b["stops_away"]) for b in towards["buses"]] == [("BMTC_R9_01", 2), ("BMTC_R9_02", 10)]
    assert towards["buses"][0]["load_pct"] == 88 and towards["buses"][0]["load_level"] == "HIGH" and towards["buses"][0]["forecast_pct"] == 91
    assert towards["least_crowded"] == {"vehicle_id": "BMTC_R9_02", "basis": "forecast at its next stop", "value_pct": 33}
    # Default seed coordinates are off this stretch. Fall back to stops, never invent an ETA.
    assert towards["buses"][0]["eta_minutes"] is None
    assert towards["buses"][0]["boarding_status"] == "unavailable"


def test_a_bus_standing_at_the_stop_counts_as_zero_stops_away(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 20, 30, status="AT_STOP")
    route = next(r for r in catalog if r.route_id == "1097")
    out = service.upcoming_buses_at_stop(database, catalog, "V-335E", route.directions[0].stops[19].name)
    buses = [b for d in out["directions"] for b in d["buses"]]
    assert [(b["vehicle_id"], b["stops_away"]) for b in buses] == [("BMTC_R9_01", 0)]
    assert buses[0]["eta_minutes"] == 0 and buses[0]["boarding_status"] == "boarding"


def test_silk_board_turnaround_agrees_with_trip_api(database, catalog, db):
    from backend.queries import plan_trip
    from tests.api.seed import leg_stop_ids

    inbound = leg_stop_ids(db, "1066", 0)
    vehicle = "BMTC_R2_09"
    put(db, "vehicle_telemetry", [
        telemetry(inbound, vehicle, len(inbound), t, route="1066", status="COMPLETED") for t in (500, 560)
    ])
    put(db, "occupancy_state", [state(inbound, vehicle, len(inbound), 480, 0, route="1066")])
    trip = plan_trip(database, catalog, "1066", 1, 1, 4)
    assert len(trip.approaching) == 1 and not trip.buses_on_leg
    option = trip.approaching[0]
    assert option.eta_minutes == 1 and option.boarding_status == "turnaround"
    out = service.upcoming_buses_at_stop(database, catalog, "500-D", "Central Silkboard")
    assert out["stop"] == "Central Silk Board - Platform 2A"
    assert len(out["directions"]) == 1
    item = out["directions"][0]["buses"][0]
    assert item["eta_minutes"] == option.eta_minutes and item["vehicle_id"] == vehicle
    assert item["load_pct"] is None and item["forecast_pct"] is None

    outbound = leg_stop_ids(db, "1066", 1)
    put(db, "vehicle_telemetry", [
        telemetry(outbound, vehicle, 1, 620, route="1066", direction=1, status="AT_STOP")
    ])
    trip = plan_trip(database, catalog, "1066", 1, 1, 4)
    assert len(trip.approaching) == 1 and not trip.buses_on_leg
    assert trip.approaching[0].boarding_status == "boarding"
    assert trip.approaching[0].bus.occupancy_pct is None
    put(db, "occupancy_state", [state(outbound, vehicle, 1, 620, 12, route="1066", direction=1)])
    out = service.upcoming_buses_at_stop(database, catalog, "500-D", "Central Silk Board")
    assert out["directions"][0]["buses"][0]["load_pct"] == 20


def test_least_crowded_falls_back_to_current_load_when_forecasts_are_missing():
    buses = [{"vehicle_id": "A", "forecast_pct": None, "load_pct": 70, "stops_away": 1}, {"vehicle_id": "B", "forecast_pct": None, "load_pct": 40, "stops_away": 4}]
    assert service.least_crowded(buses) == {"vehicle_id": "B", "basis": "load now", "value_pct": 40}
    assert service.least_crowded(buses[:1]) is None  # one bus: nothing to compare


def test_upcoming_with_an_ambiguous_stop_asks_instead_of_guessing(database, catalog):
    out = service.upcoming_buses_at_stop(database, catalog, "V-335E", "kadugodi")
    assert out["ok"] is False and sorted(out["candidates"]) == ["Kadugodi Bridge", "Kadugodi Bus Station"]


def test_upcoming_on_an_empty_database_returns_empty_lists(database, catalog):
    route = next(r for r in catalog if r.route_id == "1097")
    out = service.upcoming_buses_at_stop(database, catalog, "V-335E", route.directions[0].stops[19].name)
    assert out["ok"] and all(d["buses"] == [] and d["least_crowded"] is None for d in out["directions"])


# ---------------------------------------------------------------- occupancy and predictions
def test_one_bus_with_recent_loads_and_a_trend(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 9, 50, forecast=62.0, seconds=1100)  # 50 of 60 = 83 %
    put(db, "occupancy_state", [state(stops, "BMTC_R9_01", n, 100 * n, 6 * n) for n in range(5, 9)])
    out = service.occupancy_and_predictions(database, catalog, vehicle_id="bmtc_r9_01")  # case-insensitive
    assert out["ok"] and out["bus"]["vehicle_id"] == "BMTC_R9_01" and out["bus"]["forecast_pct"] == 62
    assert [r["load_pct"] for r in out["recent_stops"]][-1] == 83 and out["trend"] == "rising"


def test_unknown_bus_is_a_clear_failure(database, catalog):
    out = service.occupancy_and_predictions(database, catalog, vehicle_id="BMTC_R1_77")
    assert out["ok"] is False and "No data for bus" in out["message"]


def test_route_overview_counts_levels_and_lists_buses_forecast_to_be_very_crowded(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 10, 55, forecast=92.0)
    seed_bus(db, stops, "BMTC_R9_02", 12, 20, forecast=30.0)
    seed_bus(db, stops, "BMTC_R9_03", 14, None)
    out = service.occupancy_and_predictions(database, catalog, route_text="V-335E")
    assert out["buses_by_level"] == {"LOW": 1, "MODERATE": 0, "HIGH": 1} and out["no_count_yet"] == 1
    assert [b["vehicle_id"] for b in out["fullest_buses"]][:2] == ["BMTC_R9_01", "BMTC_R9_02"]
    assert [b["vehicle_id"] for b in out["forecast_very_crowded"]] == ["BMTC_R9_01"]


def test_occupancy_needs_a_bus_or_a_route(database, catalog):
    assert service.occupancy_and_predictions(database, catalog)["ok"] is False


# ---------------------------------------------------------------- headway and delay
def test_headway_flags_bunching_gaps_and_late_buses_using_the_configured_limits(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 10, 20, delay=600)
    seed_bus(db, stops, "BMTC_R9_02", 11, 20)
    seed_bus(db, stops, "BMTC_R9_03", 12, 20)
    rows = {"BMTC_R9_01": 120.0, "BMTC_R9_02": 1000.0}  # bunched, gap; the third bus has no headway
    for vehicle, seq in (("BMTC_R9_01", 10), ("BMTC_R9_02", 11)):
        with db.cursor() as cursor:
            cursor.execute("UPDATE occupancy_state SET headway_sec=%s WHERE vehicle_id=%s", (rows[vehicle], vehicle))
    db.commit()
    out = service.headway_and_delays(database, catalog, "V-335E", bunching_sec=180, gap_sec=900)
    assert [b["vehicle_id"] for b in out["bunched"]] == ["BMTC_R9_01"]
    assert [b["vehicle_id"] for b in out["service_gaps"]] == ["BMTC_R9_02"]
    assert [b["vehicle_id"] for b in out["late_buses"]] == ["BMTC_R9_01"] and out["late_buses"][0]["delay"] == "10 min late"
    assert out["headway_unknown"] == 1 and out["bunching_below_sec"] == 180


# ---------------------------------------------------------------- alerts
def test_alerts_come_with_names_bengaluru_times_and_respect_the_route_filter(database, catalog, db, stops):
    put(db, "alerts", [alert(1, 300, stop_id=stops[4]), alert(2, 100, route="1066", stop_id=stops[2])])
    out = service.active_alerts(database, catalog)
    assert out["count"] == 2 and out["alerts"][0]["time"] == "13:35" and out["alerts"][0]["stop"] and out["alerts"][0]["load_pct"] == 88
    only = service.active_alerts(database, catalog, "500-D")
    assert only["count"] == 1 and only["route"] == "500-D"
    assert service.active_alerts(database, catalog, "nope")["ok"] is False


def test_no_alerts_is_a_valid_empty_answer(database, catalog):
    assert service.active_alerts(database, catalog) == {"ok": True, "count": 0, "route": "all routes", "alerts": [], "note": "Alert times are in Bengaluru local time (IST)."}


# ---------------------------------------------------------------- proposing an action (never executes)
def proposal(database, catalog, **overrides):
    args = {"action_type": "SHORT_TURN_BUS", "route_text": "V-335E", "vehicle_id": "BMTC_R9_01", "stop_text": None,
            "rationale": "The bus is 92% full and two buses are bunched behind it."}
    return service.check_proposal(database, catalog, **{**args, **overrides})


def test_a_valid_proposal_is_normalised_and_nothing_is_written(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 10, 55)
    out = proposal(database, catalog)
    assert out["ok"] and out["pending_action"]["route_id"] == "1097" and out["pending_action"]["target_vehicle_id"] == "BMTC_R9_01"
    assert service.recent_actions(database) == []  # proposing is not executing


@pytest.mark.parametrize("overrides, fragment", [
    ({"action_type": "DELETE_EVERYTHING"}, "Unknown action"), ({"rationale": "short"}, "rationale"),
    ({"route_text": "nope"}, "No route"), ({"vehicle_id": "BMTC_R9_55"}, "not currently running"),
    ({"vehicle_id": None}, "needs the bus"), ({"action_type": "HOLD_AT_STOP_FOR_HEADWAY"}, "both the bus"),
    ({"action_type": "DISPATCH_RESERVE_BUS", "vehicle_id": None, "stop_text": "Not a stop"}, "No stop called")])
def test_bad_proposals_are_refused_with_a_reason(database, catalog, db, stops, overrides, fragment):
    seed_bus(db, stops, "BMTC_R9_01", 10, 55)
    out = proposal(database, catalog, **overrides)
    assert out["ok"] is False and fragment in out["message"]


def test_dispatching_a_reserve_bus_needs_only_a_route(database, catalog):
    out = proposal(database, catalog, action_type="DISPATCH_RESERVE_BUS", vehicle_id=None)
    assert out["ok"] and out["pending_action"]["target_vehicle_id"] is None


# ---------------------------------------------------------------- the audit log
def test_a_decision_is_written_once_with_the_simulator_time_and_listed_newest_first(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 10, 55)
    pending = proposal(database, catalog)["pending_action"]
    approved = service.record_decision(database, "approve", pending, "thread-1")
    rejected = service.record_decision(database, "reject", pending, "thread-2")
    assert approved["status"] == "APPROVED" and rejected["status"] == "REJECTED" and rejected["action_id"] > approved["action_id"]
    rows = service.recent_actions(database)
    assert [r["status"] for r in rows] == ["REJECTED", "APPROVED"] and rows[0]["route_name"] == "V-335E"
    assert rows[1]["sim_time"] is not None and rows[1]["target_vehicle_id"] == "BMTC_R9_01"
    with db.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM operator_actions")
        assert cursor.fetchone()[0] == 2  # exactly two rows: nothing else wrote


def test_an_unknown_decision_word_is_a_programming_error_not_a_row(database):
    with pytest.raises(KeyError):
        service.record_decision(database, "maybe", {"action_type": "SHORT_TURN_BUS", "route_id": "1097", "rationale": "x" * 20}, "t")
