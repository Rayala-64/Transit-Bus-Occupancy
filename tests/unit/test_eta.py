"""Known distances and a simulated clock, independent of the database."""
from datetime import UTC, datetime, timedelta

import pytest

from backend.agent.grounding import ungrounded
from backend.eta import boarding_options, travel_seconds
from backend.schemas import BusOut, DirectionOut, RouteOut, StopOut

NOW = datetime(2027, 1, 1, 8, tzinfo=UTC)
STOPS = [
    StopOut(sequence=i + 1, stop_id=str(i), name=f"Stop {i}", lat=0, lon=i * 0.0045, cum_dist_m=i * 500)
    for i in range(5)
]
LEG = DirectionOut(direction_id=0, headsign="Stop 4", shape_id="S", stops=STOPS, polyline=[(0, 0), (0, .018)])
RETURN = LEG.model_copy(update={"direction_id": 1, "headsign": "Stop 0"})
ROUTE = RouteOut(route_id="1", short_name="Test", long_name=None, directions=[LEG, RETURN])


def bus(**changes):
    values = dict(vehicle_id="BMTC_R1_01", route_id="1", route_name="Test", direction_id=0,
                  latitude=0, longitude=0, speed_kmph=20, delay_sec=120, vehicle_status="IN_TRANSIT",
                  telemetry_time=NOW, stop_sequence=1, current_stop_id="0", current_stop_name="Stop 0",
                  next_stop_id="1", next_stop_name="Stop 1", current_occupancy=None, capacity=None,
                  occupancy_pct=None, crowding_level=None, headway_sec=None, occupancy_time=None,
                  predicted_occupancy_pct=None, predicted_crowding_level=None, predicted_next_stop_id=None,
                  predicted_next_stop_name=None, prediction_time=None)
    return BusOut(**(values | changes))


def test_travel_uses_remaining_distance_and_only_intermediate_stops():
    assert travel_seconds(bus(), LEG, STOPS[4], 20, 0) == pytest.approx(417)
    halfway = bus(longitude=.00225, delay_sec=600)
    assert travel_seconds(halfway, LEG, STOPS[1], 20, 0) == pytest.approx(45, abs=1)
    assert travel_seconds(bus(speed_kmph=0), LEG, STOPS[1], 20, 0) == pytest.approx(90)
    stopped = bus(vehicle_status="AT_STOP", speed_kmph=0)
    assert travel_seconds(stopped, LEG, STOPS[1], 20, 10) == pytest.approx(99)


def test_terminal_includes_dwell_and_break_only_once():
    option, = boarding_options(ROUTE, RETURN, STOPS[0], [bus()], NOW, {}, 3)
    assert option.eta_minutes == 10 and option.boarding_status == "turnaround"
    at_end = bus(stop_sequence=5, current_stop_id="4", next_stop_id=None, vehicle_status="AT_STOP", speed_kmph=0)
    waiting, = boarding_options(ROUTE, RETURN, STOPS[0], [at_end], NOW, {at_end.vehicle_id: 10}, 3)
    assert waiting.eta_minutes == 3 and waiting.boarding_status == "turnaround"


@pytest.mark.parametrize("changes", [{"latitude": 5}, {"telemetry_time": NOW - timedelta(minutes=2)}])
def test_unreliable_position_only_reports_stops(changes):
    option, = boarding_options(ROUTE, LEG, STOPS[2], [bus(**changes)], NOW, {}, 3)
    assert option.stops_away == 2 and option.eta_minutes is None


def test_other_vehicle_time_is_not_evidence_for_this_bus():
    output = {"directions": [{"buses": [
        {"vehicle_id": "BMTC_R1_01", "eta_minutes": 3},
        {"vehicle_id": "BMTC_R1_02", "eta_minutes": 7},
    ]}]}
    assert ungrounded("BMTC_R1_01 arrives in 7 minutes.", [output]) == ["7 minutes"]
    assert ungrounded("BMTC_R1_01 in 3 min and BMTC_R1_02 in 7 min.", [output]) == []
