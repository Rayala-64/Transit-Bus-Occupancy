"""Controller lifecycle and the full event stream, on the real routes."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta

import pytest

from simulator.controller import ControllerState, SimulationController, main
from simulator.models.config import load_config
from simulator.models.events import PassengerFlowEvent, VehicleTelemetryEvent

pytestmark = pytest.mark.integration

SIM_DATE = date(2026, 11, 9)
START = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
WALL = datetime(2026, 11, 9, 14, 0, tzinfo=UTC)
TICKS_PER_HOUR = 720


@pytest.fixture(scope="module")
def config():
    return load_config("config/sim_config.yaml")


@pytest.fixture(scope="module")
def defect_config(config):
    return config.model_copy(update={"defects": config.defects.model_copy(update={"enabled": True})})


def make_controller(config, sink, **kwargs) -> SimulationController:
    kwargs.setdefault("pace", False)
    return SimulationController(config, sink, sim_date=SIM_DATE, clock=lambda: WALL, **kwargs)


def collect(config, ticks: int, **kwargs) -> list:
    output: list = []
    make_controller(config, output.append, **kwargs).start(ticks)
    return output


def wait_until(condition, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.002)


# --- Warm-up ---


def test_all_thirty_buses_report_on_the_very_first_tick(config):
    output = collect(config, 1)
    telemetry = [e for e in output if isinstance(e, VehicleTelemetryEvent)]
    assert len({e.vehicle_id for e in telemetry}) == 30 and len(telemetry) == 30


def test_no_event_is_emitted_for_the_warm_up_period(config):
    output = collect(config, 5)
    assert min(e.event_timestamp for e in output) == START


def test_warm_up_spreads_buses_along_the_route_with_passengers_on_board(config):
    output = collect(config, 1)
    telemetry = [e for e in output if isinstance(e, VehicleTelemetryEvent)]
    assert len({e.stop_sequence for e in telemetry}) >= 15
    assert len({e.direction_id for e in telemetry}) == 2


# --- Lifecycle ---


def test_state_goes_idle_then_stopped_after_a_finished_run(config):
    controller = make_controller(config, lambda e: None)
    assert controller.state is ControllerState.IDLE
    controller.start(1)
    assert controller.state is ControllerState.STOPPED


def test_tick_count_and_clock_advance(config):
    controller = make_controller(config, lambda e: None)
    controller.start(12)
    assert controller.ticks == 12
    assert controller.sim_time == START + timedelta(seconds=60)


def test_stop_ends_the_run_early(config):
    output: list = []
    controller = make_controller(config, output.append)
    controller.stop()
    controller.start(100)
    assert output == []


def test_sink_failure_stops_the_run_and_is_reported(config):
    def broken(event):
        raise ConnectionError("broker down")

    controller = make_controller(config, broken)
    with pytest.raises(ConnectionError):
        controller.start(5)
    assert controller.state is ControllerState.STOPPED


def test_two_runs_give_identical_events(config):
    assert collect(config, 200) == collect(config, 200)


def test_pause_stops_events_and_resume_continues_the_same_sequence(config):
    expected = collect(config, 300)
    output: list = []
    controller = make_controller(config, output.append)
    thread = threading.Thread(target=controller.start, args=(300,))
    thread.start()
    wait_until(lambda: len(output) > 100)
    controller.pause()
    wait_until(lambda: controller.state is ControllerState.PAUSED)
    frozen = len(output)
    time.sleep(0.05)
    assert len(output) == frozen
    controller.resume()
    thread.join(30)
    assert not thread.is_alive()
    assert output == expected


def test_stop_works_while_paused(config):
    controller = make_controller(config, lambda e: None)
    thread = threading.Thread(target=controller.start)
    controller.pause()
    thread.start()
    wait_until(lambda: controller.state is ControllerState.PAUSED)
    controller.stop()
    thread.join(30)
    assert not thread.is_alive() and controller.state is ControllerState.STOPPED


def test_reset_replays_the_run_from_the_start(config):
    first = collect(config, 50)
    output: list = []
    controller = make_controller(config, output.append)
    thread = threading.Thread(target=controller.start, args=(50,))
    controller.pause()  # hold at the first tick so the reset point is exact
    thread.start()
    wait_until(lambda: controller.state is ControllerState.PAUSED)
    controller.reset()
    controller.resume()
    thread.join(30)
    assert output == first


def test_reset_midway_starts_again_at_the_start_time(config):
    output: list = []
    controller = make_controller(config, output.append)
    seen = {"done": False}

    def sink(event):
        output.append(event)
        if len(output) == 200 and not seen["done"]:
            seen["done"] = True
            controller.reset()

    controller._sink = sink
    controller.start(20)
    assert controller.sim_time == START + timedelta(seconds=100)
    assert output[-1].event_timestamp >= START
    assert sum(1 for e in output if e.event_timestamp == START) > 30  # the start was played twice


# --- Speed ---


@pytest.mark.parametrize("multiplier", [1, 5, 10])
def test_speed_sets_the_wait_between_ticks(config, multiplier):
    waits: list[float] = []
    fast = config.model_copy(
        update={"simulation": config.simulation.model_copy(update={"speed_multiplier": multiplier})}
    )
    make_controller(fast, lambda e: None, pace=True, sleep=waits.append).start(3)
    assert len(waits) == 3
    assert max(waits) <= 5 / multiplier
    assert max(waits) > 5 / multiplier * 0.5


def test_set_speed_changes_the_wait_during_a_run(config):
    waits: list[float] = []
    controller = make_controller(config, lambda e: None, pace=True, sleep=waits.append)
    controller.set_speed(10)
    controller.start(2)
    assert max(waits) <= 0.5


def test_set_speed_rejects_unsupported_values(config):
    with pytest.raises(ValueError):
        make_controller(config, lambda e: None).set_speed(3)


def test_live_clock_resumes_at_device_time_and_reset_has_unique_ids(config):
    now = datetime(2027, 1, 1, 7, 11, 0, 400000, tzinfo=UTC)
    events, waits = [], []

    def sleep(seconds):
        nonlocal now
        waits.append(seconds)
        now += timedelta(seconds=seconds)
        if len(waits) == 1:
            controller.pause()
            now += timedelta(minutes=10)
            controller.resume()
        elif len(waits) == 2:
            controller.reset()
        else:
            controller.stop()

    controller = SimulationController(config, events.append, clock=lambda: now, sleep=sleep)
    with pytest.raises(ValueError, match="1×"):
        controller.set_speed(10)
    controller.start(4)
    assert waits == pytest.approx([4.6, 5, 5])
    assert len({event.event_id for event in events}) == len(events)
    assert {event.event_timestamp.strftime("%H:%M:%S%z") for event in events} == {
        "07:11:00+0000", "07:21:05+0000", "07:21:10+0000",
    }
    assert controller.sim_time.strftime("%H:%M") == "12:51"


@pytest.mark.parametrize("utc_hour, local_hour, peak", [(3, 8, True), (6, 11, False), (12, 17, True)])
def test_live_peak_periods_use_bengaluru_time(config, utc_hour, local_hour, peak):
    utc = WALL.replace(hour=utc_hour)
    controller = SimulationController(config, lambda event: None, clock=lambda: utc)
    assert controller.sim_time.hour == local_hour
    assert controller._passengers.is_peak(controller.sim_time.time()) is peak


def test_publishing_cannot_run_ahead_of_device():
    with pytest.raises(SystemExit) as error:
        main(["--publish", "--no-wait"])
    assert error.value.code == 2


def test_speed_does_not_change_the_events(config):
    slow = collect(config, 100, pace=True, sleep=lambda s: None)
    controller_output: list = []
    controller = make_controller(config, controller_output.append, pace=True, sleep=lambda s: None)
    controller.set_speed(10)
    controller.start(100)
    assert slow == controller_output


# --- 24 hours with defects on ---


@pytest.fixture(scope="module")
def defect_day(defect_config):
    records: list = []
    controller = make_controller(defect_config, lambda e: None)
    controller._sink = lambda e: records.append((e, controller.sim_time))
    controller.start(24 * TICKS_PER_HOUR)
    return records, controller


def test_every_event_of_a_day_is_valid_and_ids_do_not_collide(defect_day):
    records, _ = defect_day
    counts = Counter(e.event_id for e, _ in records)
    assert set(counts.values()) <= {1, 2}  # 2 only for deliberate duplicates
    assert all(isinstance(e, (VehicleTelemetryEvent, PassengerFlowEvent)) for e, _ in records)
    for event, _ in records[::101]:
        type(event).model_validate(event.model_dump())


def test_no_event_is_lost_when_defects_are_on(defect_day):
    records, controller = defect_day
    stats = controller.injector.stats
    assert len({e.event_id for e, _ in records}) == stats.events_in
    assert len(records) == stats.events_in + stats.duplicates


def test_tc11_measured_defect_rates_match_the_config(defect_day, defect_config):
    records, _ = defect_day
    d = defect_config.defects
    unique = len({e.event_id for e, _ in records})
    duplicates = len(records) - unique
    delays = [(sent - e.event_timestamp).total_seconds() for e, sent in records]
    late = sum(1 for x in delays if 30 <= x <= 90)
    very_late = sum(1 for x in delays if x >= 150)
    assert duplicates / unique == pytest.approx(d.duplicate_rate, abs=0.005)
    assert late / unique == pytest.approx(d.late_rate, abs=0.005)
    assert very_late / unique == pytest.approx(d.very_late_rate, abs=0.002)


def test_late_events_arrive_out_of_order(defect_day):
    records, _ = defect_day
    timestamps = [e.event_timestamp for e, _ in records]
    assert any(b < a for a, b in zip(timestamps, timestamps[1:]))


def test_defects_off_gives_events_in_time_order(config):
    timestamps = [e.event_timestamp for e in collect(config, 300)]
    assert timestamps == sorted(timestamps)


# --- Command line ---


def test_dry_run_prints_valid_json_lines():
    result = subprocess.run(
        [sys.executable, "-m", "simulator.controller", "--dry-run", "--hours", "0.05", "--no-wait"],
        capture_output=True, text=True, encoding="utf-8", timeout=90, check=True,
    )
    lines = result.stdout.splitlines()
    assert len(lines) >= 36 * 30
    for line in lines:
        data = json.loads(line)
        model = VehicleTelemetryEvent if data["event_type"] == "VEHICLE_TELEMETRY" else PassengerFlowEvent
        model.model_validate(data)


def test_command_line_without_dry_run_explains_why():
    result = subprocess.run(
        [sys.executable, "-m", "simulator.controller"], capture_output=True, text=True, timeout=60
    )
    assert result.returncode != 0 and "dry-run" in result.stderr
