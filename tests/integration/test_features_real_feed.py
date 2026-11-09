"""The feature logic on real simulator output (3 simulated hours, 30 buses, the real BMTC routes)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

import pytest

from ml.features import FEATURE_COLUMNS, StopVisit, load_leg_lengths, training_examples
from simulator.controller import SimulationController
from simulator.models.config import load_config

pytestmark = pytest.mark.integration

TICKS = 3 * 720  # three simulated hours


@pytest.fixture(scope="module")
def visits():
    config = load_config("config/sim_config.yaml")
    events = []
    SimulationController(config, events.append, sim_date=date(2026, 11, 9), pace=False).start(max_ticks=TICKS)
    return [StopVisit.from_mapping(e.model_dump()) for e in events if e.event_type == "PASSENGER_FLOW"]


@pytest.fixture(scope="module")
def legs():
    return load_leg_lengths("data/gtfs_processed")


def test_there_are_examples_and_all_of_them_are_predictable(visits, legs):
    examples = training_examples(visits, legs)
    assert len(examples) > 1000
    assert all(e.features.predictable for e in examples)
    assert all(e.features.stop_sequence <= e.features.num_stops - 2 for e in examples)


def test_every_label_is_the_same_buses_next_stop(visits, legs):
    by_bus = defaultdict(list)
    for v in sorted(visits, key=lambda v: v.event_timestamp):
        by_bus[v.vehicle_id].append(v)
    next_visit = {(v.vehicle_id, v.event_timestamp): nxt for bus in by_bus.values() for v, nxt in zip(bus, bus[1:])}
    examples = training_examples(visits, legs)
    for e in examples:
        nxt = next_visit[(e.features.vehicle_id, e.features.event_timestamp)]
        assert nxt.stop_sequence == e.features.stop_sequence + 1 and nxt.direction_id == e.features.direction_id
        assert e.target_occupancy_pct == pytest.approx(100 * nxt.current_occupancy / nxt.total_capacity)
        assert nxt.event_timestamp > e.features.event_timestamp  # the label is strictly in the future


def test_feature_values_are_in_sensible_ranges(visits, legs):
    for e in training_examples(visits, legs)[::25]:
        f = e.features
        assert 0 <= f.current_occupancy_pct <= 100 and 0 <= e.target_occupancy_pct <= 100
        assert 0 <= f.hour_of_day <= 23 and 0 < f.stop_fraction <= 1 and f.num_stops - f.stop_sequence >= 2
        assert f.headway_sec is None or f.headway_sec >= 0
        assert len(f.vector()) == len(FEATURE_COLUMNS)


def test_the_same_visits_always_give_the_same_examples(visits, legs):
    assert training_examples(visits, legs) == training_examples(list(reversed(visits)), legs)


def test_a_net_flow_of_the_first_stop_is_just_that_stop(visits, legs):
    firsts = [e.features for e in training_examples(visits, legs) if e.features.stop_sequence == 1]
    assert firsts and all(f.recent_net_flow == f.current_stop_boarding - f.current_stop_alighting for f in firsts)
