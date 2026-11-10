"""Overcrowding alerts: when they fire, when they must not, and that a replay cannot create a second one."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from db.db_writer import TABLES, prepare_rows
from db.windows import WINDOW_SECONDS, window_bounds
from ml.features import FeatureState, StopVisit
from simulator.models.pipeline_config import CrowdingSettings
from streaming.enrichment import Enricher, make_alert_id
from streaming.output_models import AlertEvent, AlertType

T0 = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
CROWDING = CrowdingSettings(moderate_from_pct=50, high_from_pct=85)  # 85 % of 60 seats = 51 passengers
LEGS = {("1097", 0): 40}
NEXT_STOPS = {("1097", 0, s): f"STOP{s}" for s in range(1, 41)}


class FixedModel:
    """Stands in for LightGBM: always predicts the same percentage."""

    version = "fixed"

    def __init__(self, percent: float) -> None:
        self.percent = percent

    def predict(self, vectors):
        return [self.percent] * len(vectors)


def visit(number=1, vehicle="BMTC_R1_01", sequence=3, previous=48, boarding=6, alighting=0, route="1097", minute=0) -> StopVisit:
    return StopVisit(
        f"evt_pax_{number:016x}", T0 + timedelta(minutes=minute), vehicle, route, 0, f"STOP{sequence}", sequence,
        boarding, alighting, previous + boarding - alighting, 60)


def enricher(predicted=40.0) -> Enricher:
    return Enricher(FeatureState(LEGS), FixedModel(predicted), NEXT_STOPS, CROWDING)


def alerts_for(*visits, predicted=40.0, types=None):
    found = enricher(predicted).process(list(visits)).alerts
    return [a for a in found if types is None or a.alert_type in types]


# --- OVERCROWDING: the bus crosses the high level at this stop ---


def test_a_bus_that_crosses_85_percent_raises_one_alert():
    [alert] = alerts_for(visit(previous=48, boarding=6))  # 80 % -> 90 %
    assert alert.alert_type is AlertType.OVERCROWDING and alert.severity == "HIGH"
    assert alert.occupancy_pct == pytest.approx(90.0) and alert.predicted_occupancy_pct is None
    assert (alert.vehicle_id, alert.route_id, alert.stop_id) == ("BMTC_R1_01", "1097", "STOP3")
    assert alert.created_at == T0 and "BMTC_R1_01" in alert.message and "90%" in alert.message


def test_reaching_exactly_85_percent_counts():
    assert len(alerts_for(visit(previous=50, boarding=1))) == 1  # 51 of 60 = 85.0 %


def test_a_bus_that_stays_full_does_not_alert_again():
    assert alerts_for(visit(previous=54, boarding=2)) == []  # 90 % -> 93 %: already crowded


def test_a_bus_that_stays_below_does_not_alert():
    assert alerts_for(visit(previous=30, boarding=5)) == []


def test_a_bus_that_empties_does_not_alert():
    assert alerts_for(visit(previous=58, boarding=0, alighting=20)) == []


def test_a_bus_that_crosses_again_later_alerts_again():
    first = visit(1, sequence=3, previous=48, boarding=6, minute=0)
    down = visit(2, sequence=4, previous=54, boarding=0, alighting=10, minute=2)
    second = visit(3, sequence=5, previous=44, boarding=10, minute=4)
    assert [a.stop_id for a in alerts_for(first, down, second)] == ["STOP3", "STOP5"]


def test_an_alert_does_not_need_the_route_to_be_known():
    # The event alone is enough for this alert. The route is not in the GTFS reference, so nothing else is produced.
    batch = enricher().process([visit(route="9999")])
    assert len(batch.alerts) == 1 and batch.occupancy_states == [] and batch.predictions == []


def test_an_unknown_route_does_not_stop_the_known_ones_in_the_same_batch():
    batch = enricher().process([visit(1, route="9999"), visit(2, vehicle="BMTC_R1_02", previous=10, boarding=2, minute=1)])
    assert len(batch.occupancy_states) == 1 and batch.occupancy_states[0].vehicle_id == "BMTC_R1_02"


def test_a_stop_number_outside_the_leg_is_not_enriched_but_does_not_crash():
    batch = enricher().process([visit(sequence=99, previous=10, boarding=2)])
    assert batch.occupancy_states == [] and batch.alerts == []


# --- PREDICTED_OVERCROWDING: the model expects the high level at the next stop ---


def test_a_predicted_crossing_raises_an_alert_for_the_next_stop():
    [alert] = alerts_for(visit(previous=38, boarding=4), predicted=88.0)  # 70 % now, 88 % expected
    assert alert.alert_type is AlertType.PREDICTED_OVERCROWDING
    assert alert.stop_id == "STOP4" and alert.predicted_occupancy_pct == pytest.approx(88.0)
    assert alert.occupancy_pct == pytest.approx(100 * 42 / 60) and "predicted" in alert.message


def test_no_predicted_alert_when_the_bus_is_already_crowded():
    assert alerts_for(visit(previous=48, boarding=6), predicted=95.0, types={AlertType.PREDICTED_OVERCROWDING}) == []


def test_no_predicted_alert_when_the_prediction_stays_below():
    assert alerts_for(visit(previous=30, boarding=4), predicted=84.9) == []


# --- identity and replay ---


def test_the_same_event_always_gives_the_same_alert_id():
    assert make_alert_id("evt_pax_0000000000000001", AlertType.OVERCROWDING) == make_alert_id("evt_pax_0000000000000001", AlertType.OVERCROWDING)


def test_different_events_or_types_give_different_ids():
    ids = {make_alert_id(e, t) for e in ("evt_pax_0000000000000001", "evt_pax_0000000000000002") for t in AlertType}
    assert len(ids) == 4


def test_a_replayed_batch_gives_identical_alerts():
    enrich = enricher()
    batch = [visit(1, previous=48, boarding=6), visit(2, vehicle="BMTC_R1_02", previous=44, boarding=10, minute=1)]
    assert enrich.process(batch).alerts == enrich.process(batch).alerts


def test_the_alert_threshold_comes_from_the_crowding_settings():
    strict = Enricher(FeatureState(LEGS), FixedModel(40.0), NEXT_STOPS, CrowdingSettings(moderate_from_pct=40, high_from_pct=70))
    assert len(strict.process([visit(previous=40, boarding=4)]).alerts) == 1  # 66.7 % -> 73.3 %: crosses 70 %


# --- the message itself ---


def test_the_alert_row_has_exactly_the_alerts_table_columns():
    [alert] = alerts_for(visit())
    row = alert.to_row()
    assert set(row) == set(TABLES["alerts"].columns) and len(prepare_rows(TABLES["alerts"], [row])) == 1


@pytest.mark.parametrize("changes", [{"alert_id": "alert_xyz"}, {"severity": "LOW"}, {"alert_type": "OTHER"},
                                     {"occupancy_pct": 120}, {"unexpected": 1}])
def test_a_bad_alert_is_rejected(changes):
    [alert] = alerts_for(visit())
    with pytest.raises(ValidationError):
        AlertEvent(**{**alert.model_dump(), **changes})


def test_an_alert_survives_a_trip_through_json():
    [alert] = alerts_for(visit())
    assert AlertEvent.model_validate_json(alert.model_dump_json()) == alert


# --- which 5-minute windows an incoming batch touches ---


def test_no_timestamps_touch_no_windows():
    assert window_bounds([]) is None


def test_windows_start_on_multiples_of_five_minutes():
    low, high = window_bounds([T0 + timedelta(seconds=90), T0 + timedelta(seconds=200)])
    assert (low, high) == (T0, T0 + timedelta(seconds=WINDOW_SECONDS))


def test_an_event_exactly_on_a_boundary_belongs_to_the_window_that_starts_there():
    low, high = window_bounds([T0 + timedelta(minutes=5)])
    assert (low, high) == (T0 + timedelta(minutes=5), T0 + timedelta(minutes=10))


def test_a_batch_that_spans_several_windows_covers_all_of_them():
    low, high = window_bounds([T0 + timedelta(minutes=1), T0 + timedelta(minutes=12)])
    assert (low, high) == (T0, T0 + timedelta(minutes=15))
