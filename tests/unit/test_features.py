"""Feature logic: correctness, no use of the future, safe replays, and label pairing by vehicle."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ml.features import (
    FEATURE_COLUMNS,
    HEADWAY_HISTORY_PER_STOP,
    FeatureState,
    StopVisit,
    feature_matrix,
    load_leg_lengths,
    training_examples,
)
from simulator.clock import BENGALURU
from simulator.models.events import PassengerFlowEvent

T0 = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
LEGS = {("1097", 0): 46, ("1097", 1): 43, ("T", 0): 5}  # "T" is a tiny 5-stop leg for boundary tests


def visit(vehicle="BMTC_R1_01", seq=1, minute=0.0, board=3, alight=1, occ=10, route="1097", direction=0, stop=None):
    return StopVisit(
        event_id=f"evt_pax_{abs(hash((vehicle, seq, minute, direction))) % 16**16:016x}",
        event_timestamp=T0 + timedelta(minutes=minute), vehicle_id=vehicle, route_id=route, direction_id=direction,
        stop_id=stop or f"{route}-{direction}-S{seq}", stop_sequence=seq, boarding_count=board, alighting_count=alight,
        current_occupancy=occ, total_capacity=60,
    )


def rows_for(visits, legs=LEGS):
    state = FeatureState(legs)
    return [state.observe(v) for v in visits]


# --- basic feature values ---


def test_basic_feature_values():
    row = rows_for([visit(seq=5, occ=15, board=4, alight=2)])[0]
    assert row.current_occupancy_pct == pytest.approx(25.0)
    assert (row.current_stop_boarding, row.current_stop_alighting) == (4, 2)
    assert row.hour_of_day == 8 and row.stop_sequence == 5
    assert row.num_stops == 46 and row.stop_fraction == pytest.approx(5 / 46)


def test_vector_follows_feature_columns_and_missing_headway_is_nan():
    row = rows_for([visit(seq=5, occ=15)])[0]
    vector = row.vector()
    assert len(vector) == len(FEATURE_COLUMNS) == len(set(FEATURE_COLUMNS)) == 8
    assert math.isnan(vector[FEATURE_COLUMNS.index("headway_sec")])
    assert vector[FEATURE_COLUMNS.index("current_occupancy_pct")] == pytest.approx(25.0)


def test_hour_of_day_comes_from_the_event_time():
    assert rows_for([visit(minute=14 * 60 + 5)])[0].hour_of_day == 22


def test_live_features_use_service_hour_without_changing_utc_event_time():
    state = FeatureState(LEGS, service_timezone=BENGALURU)
    event = visit(minute=10 * 60 + 35)  # 18:35 UTC, 00:05 IST next day
    row = state.observe(event)
    assert row.hour_of_day == 0
    assert row.event_timestamp == event.event_timestamp


# --- predictable: the bus empties at the last stop, so s+1 must not be the last stop (C3) ---


def test_only_stops_before_the_second_last_are_predictable():
    rows = rows_for([visit(route="T", seq=s, minute=s) for s in range(1, 6)])
    assert [r.predictable for r in rows] == [True, True, True, False, False]


# --- headway ---


def test_headway_is_missing_for_the_first_bus_and_measured_for_the_next():
    first, second = rows_for([visit("A", 3, 0, stop="X"), visit("B", 3, 5, stop="X")])
    assert first.headway_sec is None and second.headway_sec == pytest.approx(300)


def test_headway_ignores_the_same_bus_and_uses_the_nearest_earlier_other_bus():
    rows = rows_for([visit("A", 3, 0, stop="X"), visit("B", 3, 10, stop="X"), visit("A", 3, 90, stop="X"),
                     visit("C", 3, 95, stop="X")])
    assert [r.headway_sec for r in rows] == [None, 600, 4800, 300]  # A@90 sees B@10; C@95 sees A@90


def test_headway_is_kept_apart_by_route_direction_and_stop():
    rows = rows_for([visit("A", 3, 0, stop="X"), visit("B", 3, 5, stop="Y"), visit("C", 3, 6, stop="X", direction=1),
                     visit("D", 3, 7, stop="X", route="T")])
    assert all(r.headway_sec is None for r in rows)


def test_the_headway_history_per_stop_is_bounded():
    state = FeatureState(LEGS)
    for i in range(HEADWAY_HISTORY_PER_STOP + 30):
        state.observe(visit(f"V{i}", 3, i, stop="X"))
    assert len(state._stop_visits[("1097", 0, "X")]) == HEADWAY_HISTORY_PER_STOP


# --- recent net flow: this stop and the 2 before it ---


def test_net_flow_sums_the_last_three_stops():
    visits = [visit(seq=1, minute=0, board=3, alight=1), visit(seq=2, minute=2, board=0, alight=1),
              visit(seq=3, minute=4, board=5, alight=1), visit(seq=4, minute=6, board=6, alight=1)]
    assert [r.recent_net_flow for r in rows_for(visits)] == [2, 1, 5, 8]  # 2 | 2-1 | 2-1+4 | -1+4+5


def test_net_flow_skips_a_stop_whose_event_is_missing():
    rows = rows_for([visit(seq=1, minute=0, board=9, alight=0), visit(seq=3, minute=4, board=2, alight=0)])
    assert rows[1].recent_net_flow == 11  # stop 1 is still within 2 stops of stop 3


def test_net_flow_ignores_stops_more_than_two_before():
    rows = rows_for([visit(seq=1, minute=0, board=9, alight=0), visit(seq=5, minute=8, board=2, alight=0)])
    assert rows[1].recent_net_flow == 2


def test_net_flow_is_separate_per_bus_and_direction():
    rows = rows_for([visit("A", 1, 0, board=9, alight=0), visit("B", 2, 2, board=1, alight=0),
                     visit("A", 2, 3, board=1, alight=0, direction=1)])
    assert [r.recent_net_flow for r in rows] == [9, 1, 1]


def test_net_flow_ignores_entries_from_an_earlier_trip():
    rows = rows_for([visit(seq=1, minute=0, board=9, alight=0), visit(seq=2, minute=20, board=1, alight=0)])
    assert rows[1].recent_net_flow == 1  # 20 minutes apart: not the same run


def test_net_flow_keeps_working_when_a_bus_starts_the_next_trip_in_the_same_direction():
    # Regression test: pruning by stop number once deleted the new trip's entries (stop 1 < highest stop - 6).
    first_trip = [visit("A", s, minute=2 * s, board=1, alight=0, route="1097") for s in range(1, 41)]
    second_trip = [visit("A", s, minute=300 + 2 * s, board=2, alight=0) for s in range(1, 6)]
    rows = rows_for(first_trip + second_trip)
    assert [r.recent_net_flow for r in rows[-5:]] == [2, 4, 6, 6, 6]


def test_old_net_flow_entries_are_forgotten_so_memory_stays_small():
    state = FeatureState(LEGS)
    for s in range(1, 41):
        state.observe(visit("A", s, minute=2 * s))
    assert len(state._net_flow[("A", 0)]) <= 32  # about 1 hour of stops (retention), not all 40


# --- no use of the future ---


def test_features_ignore_later_events_even_when_the_state_already_holds_them():
    # A state that has already seen newer events (as after a restart or a replay) must still compute
    # a visit's features from the past only. We fill it with scrambled future events, then re-observe.
    base = [visit(v, s, minute=2 * s + k, board=(s * 7 + k) % 6, alight=(s + k) % 3, occ=5 + s)
            for k, v in enumerate(["A", "B", "C"]) for s in range(1, 13)]
    ordered = sorted(base, key=lambda v: (v.event_timestamp, v.vehicle_id))
    reference = rows_for(ordered)
    for k in (3, 10, 17, 30):
        scrambled_future = [
            replace(v, boarding_count=50, alighting_count=0, current_occupancy=59,
                    event_timestamp=v.event_timestamp + timedelta(seconds=1)) for v in ordered[k + 1 :]
        ]
        state = FeatureState(LEGS)
        for v in ordered[: k + 1] + scrambled_future:
            state.observe(v)
        assert state.observe(ordered[k]) == reference[k], f"row {k} depends on later events"


def test_observing_a_visit_again_gives_the_identical_row_even_after_newer_visits():
    visits = [visit("A", 3, 0, stop="X"), visit("B", 3, 5, stop="X"), visit("A", 4, 2, board=4),
              visit("A", 5, 4, board=2), visit("C", 3, 12, stop="X"), visit("A", 6, 6, board=7)]
    ordered = sorted(visits, key=lambda v: v.event_timestamp)
    state = FeatureState(LEGS)
    first_pass = [state.observe(v) for v in ordered]
    assert [state.observe(v) for v in ordered] == first_pass  # a whole batch replayed
    assert state.observe(ordered[1]) == first_pass[1]  # a single old event replayed late


def test_a_visit_replayed_forty_minutes_late_still_gives_the_identical_row():
    visits = [visit(seq=s, minute=2 * s, board=s % 5, alight=s % 3, occ=10 + s) for s in range(1, 41)]
    state = FeatureState(LEGS)
    first_pass = [state.observe(v) for v in visits]
    assert state.observe(visits[19]) == first_pass[19]  # stop 20 replayed when stop 40 (40 minutes later) has been seen


# --- bad input ---


def test_an_unknown_leg_is_rejected():
    with pytest.raises(ValueError, match="unknown leg"):
        FeatureState(LEGS).observe(visit(route="9999"))


def test_a_stop_sequence_beyond_the_leg_is_rejected():
    with pytest.raises(ValueError, match="outside 1..5"):
        FeatureState(LEGS).observe(visit(route="T", seq=6))


# --- training examples ---


def test_labels_are_paired_by_vehicle_not_by_trip():
    # Two buses share the same route, direction and stop numbers (and in the real data the same trip_id).
    visits = [visit("A", 1, 0, occ=10), visit("B", 1, 0.5, occ=40), visit("A", 2, 2, occ=12), visit("B", 2, 2.5, occ=45)]
    targets = {e.features.vehicle_id: e.target_occupancy_pct for e in training_examples(visits, LEGS)}
    assert targets == {"A": pytest.approx(20.0), "B": pytest.approx(75.0)}


def test_the_last_two_stops_have_no_example_and_the_rest_do():
    visits = [visit(route="T", seq=s, minute=s, occ=10 * s) for s in range(1, 6)]
    examples = training_examples(visits, LEGS)
    assert [e.features.stop_sequence for e in examples] == [1, 2, 3]
    assert examples[2].target_occupancy_pct == pytest.approx(100 * 40 / 60)  # the label of stop 3 is stop 4


def test_a_missing_next_event_gives_no_example():
    visits = [visit(seq=1, minute=0), visit(seq=3, minute=4)]  # stop 2 never arrived
    assert training_examples(visits, LEGS) == []


def test_a_new_direction_is_not_treated_as_the_next_stop():
    visits = [visit(seq=1, minute=0), visit(seq=2, minute=2, direction=1)]
    assert training_examples(visits, LEGS) == []


def test_duplicate_events_do_not_create_extra_examples():
    visits = [visit(seq=1, minute=0), visit(seq=1, minute=0), visit(seq=2, minute=2)]
    assert len(training_examples(visits, LEGS)) == 1


def test_input_order_does_not_change_the_result():
    visits = [visit(v, s, minute=2 * s + k, occ=5 + s) for k, v in enumerate("ABC") for s in range(1, 8)]
    forward = training_examples(visits, LEGS)
    assert training_examples(list(reversed(visits)), LEGS) == forward and len(forward) > 0


def test_feature_matrix_has_one_row_per_example_in_column_order():
    visits = [visit(seq=s, minute=2 * s, occ=6 * s) for s in range(1, 5)]
    examples = training_examples(visits, LEGS)
    x, y = feature_matrix(examples)
    assert len(x) == len(y) == len(examples) and all(len(row) == len(FEATURE_COLUMNS) for row in x)


# --- reading events and the leg table ---


def test_visit_can_be_built_from_a_real_event_dump():
    event = PassengerFlowEvent(
        event_id="evt_pax_0123456789abcdef", event_timestamp=T0, ingested_at=T0, vehicle_id="BMTC_R1_01",
        route_id="1097", trip_id="4759", direction_id=0, stop_sequence=7, stop_id="S7", boarding_count=3,
        alighting_count=1, previous_occupancy=8, current_occupancy=10, total_capacity=60, available_capacity=50,
        seated_passengers=10, standing_passengers=0,
    )
    built = StopVisit.from_mapping(event.model_dump())  # timestamps arrive as ISO strings ending in Z
    assert built.event_timestamp == T0 and built.stop_sequence == 7 and built.current_occupancy == 10


def test_leg_lengths_are_read_from_trips_csv(tmp_path):
    (tmp_path / "trips.csv").write_text(
        "route_id,direction_id,trip_id,shape_id,trip_headsign,num_stops,leg_length_m\n"
        "1097,0,4759,s,Kadugodi,46,30189.98\n1097,1,4821,s,Majestic,43,27618.0\n", encoding="utf-8")
    assert load_leg_lengths(tmp_path) == {("1097", 0): 46, ("1097", 1): 43}


@pytest.mark.skipif(not Path("data/gtfs_processed/trips.csv").exists(), reason="processed GTFS not built")
def test_the_real_feed_has_six_legs_of_36_to_46_stops():
    lengths = load_leg_lengths("data/gtfs_processed")
    assert len(lengths) == 6 and all(36 <= n <= 46 for n in lengths.values())
