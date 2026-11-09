"""Occupancy states and predictions: correct content, and the same answer however the work is split or restarted."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest

from ml.features import FeatureState, StopVisit
from ml.model import OccupancyModel
from simulator.models.events import PassengerFlowEvent
from simulator.models.pipeline_config import CrowdingLevel, CrowdingSettings
from streaming.enrichment import Enricher, visit_from_event

T0 = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
NUM_STOPS = 40
LEGS = {("1097", 0): NUM_STOPS}
NEXT_STOPS = {("1097", 0, s): f"STOP{s}" for s in range(1, NUM_STOPS + 1)}
CROWDING = CrowdingSettings(moderate_from_pct=50, high_from_pct=85)


@pytest.fixture(scope="module")
def model():
    return OccupancyModel.load()


def make_enricher(model, next_stops=NEXT_STOPS):
    return Enricher(FeatureState(LEGS), model, next_stops, CROWDING)


def bus_visits(vehicle: str, offset_min: float, stops=NUM_STOPS) -> list[StopVisit]:
    """One bus driving a whole leg, boarding and alighting with fixed deterministic numbers."""
    rng = random.Random(vehicle)
    occupancy, visits = 0, []
    for s in range(1, stops + 1):
        alight = min(occupancy, rng.randint(0, 4))
        board = min(60 - (occupancy - alight), rng.randint(0, 8))
        occupancy += board - alight
        visits.append(StopVisit(
            f"evt_pax_{abs(hash((vehicle, s))) % 16**16:016x}", T0 + timedelta(minutes=offset_min + 2 * s), vehicle,
            "1097", 0, f"STOP{s}", s, board, alight, occupancy, 60))
    return visits


def fleet_visits() -> list[StopVisit]:
    return sorted([v for i, name in enumerate(["BMTC_R1_01", "BMTC_R1_02", "BMTC_R1_03"]) for v in bus_visits(name, 3 * i)],
                  key=lambda v: (v.event_timestamp, v.vehicle_id))


# --- content ---


def test_every_visit_gets_an_occupancy_state(model):
    visits = bus_visits("BMTC_R1_01", 0)
    batch = make_enricher(model).process(visits)
    assert len(batch.occupancy_states) == NUM_STOPS
    first = batch.occupancy_states[0]
    assert first.source_event_id == visits[0].event_id and first.stop_id == "STOP1"
    assert first.occupancy_pct == pytest.approx(100 * visits[0].current_occupancy / 60)
    assert first.event_timestamp == visits[0].event_timestamp


def test_the_last_two_stops_get_no_prediction_and_the_rest_do(model):
    batch = make_enricher(model).process(bus_visits("BMTC_R1_01", 0))
    assert [p.current_stop_id for p in batch.predictions] == [f"STOP{s}" for s in range(1, NUM_STOPS - 1)]


def test_a_prediction_names_the_next_stop_and_carries_the_event_time(model):
    visits = bus_visits("BMTC_R1_01", 0)
    batch = make_enricher(model).process(visits)
    third = batch.predictions[2]
    assert third.predicted_next_stop_id == "STOP4" and third.prediction_time == visits[2].event_timestamp
    assert third.model_version == model.version and third.source_event_id == visits[2].event_id


def test_predictions_are_percentages_with_a_matching_crowding_level(model):
    for p in make_enricher(model).process(fleet_visits()).predictions:
        assert 0 <= p.predicted_occupancy_pct <= 100
        assert p.predicted_crowding_level == CROWDING.level(p.predicted_occupancy_pct)


def test_crowding_levels_follow_the_thresholds(model):
    levels = {CROWDING.level(x) for x in (0, 49.9, 50, 84.9, 85, 100)}
    assert levels == {CrowdingLevel.LOW, CrowdingLevel.MODERATE, CrowdingLevel.HIGH}
    states = make_enricher(model).process(fleet_visits()).occupancy_states
    assert all(s.crowding_level == CROWDING.level(s.occupancy_pct) for s in states)


def test_headway_appears_once_another_bus_has_been_at_the_stop(model):
    states = make_enricher(model).process(fleet_visits()).occupancy_states
    by_bus_stop = {(s.vehicle_id, s.stop_sequence): s.headway_sec for s in states}
    assert by_bus_stop[("BMTC_R1_01", 5)] is None  # first bus: nobody before it
    assert by_bus_stop[("BMTC_R1_02", 5)] == pytest.approx(3 * 60)  # started 3 minutes later


def test_a_missing_next_stop_skips_only_that_prediction(model):
    gap = {k: v for k, v in NEXT_STOPS.items() if k[2] != 4}
    batch = make_enricher(model, gap).process(bus_visits("BMTC_R1_01", 0))
    assert len(batch.occupancy_states) == NUM_STOPS and len(batch.predictions) == NUM_STOPS - 2 - 1


def test_an_empty_stop_lookup_is_refused(model):
    with pytest.raises(ValueError, match="gtfs_reference"):
        Enricher(FeatureState(LEGS), model, {}, CROWDING)


def test_an_empty_batch_gives_an_empty_result(model):
    batch = make_enricher(model).process([])
    assert batch.occupancy_states == [] and batch.predictions == []


# --- the same answer however the work is split (replay, batching, restart) ---


def test_processing_the_same_batch_twice_gives_identical_output(model):
    enricher, visits = make_enricher(model), fleet_visits()
    enricher.process(visits[:-20])
    batch = visits[-20:]  # the last micro-batch, about 13 minutes of events
    assert enricher.process(batch) == enricher.process(batch)  # replayed after a crash


def test_the_order_inside_a_batch_does_not_matter(model):
    visits = fleet_visits()
    shuffled = random.Random(1).sample(visits, len(visits))
    assert make_enricher(model).process(shuffled) == make_enricher(model).process(visits)


def test_small_batches_give_the_same_output_as_one_big_batch(model):
    visits, enricher = fleet_visits(), make_enricher(model)
    rng, pieces, i = random.Random(7), [], 0
    while i < len(visits):
        size = rng.randint(1, 9)
        pieces.append(visits[i : i + size])
        i += size
    states, predictions = [], []
    for piece in pieces:
        batch = enricher.process(piece)
        states += batch.occupancy_states
        predictions += batch.predictions
    whole = make_enricher(model).process(visits)
    assert states == whole.occupancy_states and predictions == whole.predictions


def test_a_restarted_job_seeded_from_stored_events_continues_exactly_where_the_old_one_was(model):
    visits = fleet_visits()
    cut = int(len(visits) * 0.6)
    continuous = make_enricher(model)
    continuous.process(visits[:cut])
    expected = continuous.process(visits[cut:])

    restarted = make_enricher(model)  # a new process: empty memory ...
    assert restarted.seed(visits[:cut]) == cut  # ... rebuilt from what was stored
    assert restarted.process(visits[cut:]) == expected


def test_a_batch_replayed_after_a_restart_gives_the_original_output(model):
    visits = fleet_visits()
    cut = int(len(visits) * 0.8)
    original = make_enricher(model)
    original.process(visits[:cut])
    batch = visits[cut : cut + 12]
    expected = original.process(batch)

    after_crash = make_enricher(model)
    after_crash.seed(visits[: cut + 12])  # the database already holds the batch that was being processed
    assert after_crash.process(batch) == expected


# --- conversion ---


def test_a_visit_is_built_from_a_passenger_event():
    event = PassengerFlowEvent(
        event_id="evt_pax_0123456789abcdef", event_timestamp=T0, ingested_at=T0, vehicle_id="BMTC_R1_01", route_id="1097",
        trip_id="4759", direction_id=0, stop_sequence=7, stop_id="S7", boarding_count=3, alighting_count=1,
        previous_occupancy=8, current_occupancy=10, total_capacity=60, available_capacity=50, seated_passengers=10,
        standing_passengers=0,
    )
    visit = visit_from_event(event)
    assert (visit.event_id, visit.stop_sequence, visit.boarding_count, visit.current_occupancy) == ("evt_pax_0123456789abcdef", 7, 3, 10)
    assert visit.event_timestamp == T0
