"""
MODULE: simulator/controller.py

PURPOSE:
Central orchestration module responsible for controlling the
entire bus simulation lifecycle.

CORE RESPONSIBILITIES:
1. Initialize the simulation using configuration parameters.
2. Prepare the bus fleet and perform the initial warm-up.
3. Advance the simulation clock through periodic ticks.
4. Coordinate bus movement and event generation.
5. Inject simulated duplicate and late events when enabled.
6. Send generated events to a configurable event sink.
7. Support pause, resume, reset and stop.

EVENT EXECUTION FLOW:
Simulation Tick -> Every bus performs its movement step 
-> EventGenerator converts simulation results into events
-> DefectInjector processes events and introduces configured defects 
-> Event Sink receives the resulting events

EVENT SINK:
The controller uses a Callable-based sink interface rather than
directly depending on Kafka.

Available execution modes:
- Dry-run: Events are printed to the console.
- Publish: Events are sent to Kafka using KafkaPublisher.publish.

This separation allows the simulation logic to operate independently
of the messaging infrastructure.

THREADING:
Interactive commands are received through a thread-safe queue.
Commands are applied between simulation ticks, preventing a command
from interrupting an ongoing tick.

Live ticks track the device clock. Fixed dates and configurable pacing
are reserved for offline fixtures.

DEPENDENCIES:
- simulator.event_generator
- simulator.models.config
- simulator.models.kafka_config (Kafka publishing mode)
- simulator.passenger_sim
- simulator.route_manager
- simulator.vehicle_sim
- simulator.kafka_publisher (Kafka publishing mode)

ENTRY POINT:
Can be executed as a Python module:

    python -m simulator.controller --dry-run
    python -m simulator.controller --publish

This module coordinates simulation execution but delegates
passenger simulation, vehicle movement, event generation and
Kafka publishing to their respective modules.

"""

from __future__ import annotations

import argparse
import logging
import queue
import secrets
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from simulator.clock import BENGALURU
from simulator.event_generator import Clock, DefectInjector, Event, EventGenerator, wall_clock
from simulator.models.config import SimConfig, load_config
from simulator.passenger_sim import PassengerSimulator
from simulator.route_manager import RouteManager
from simulator.vehicle_sim import Bus, start_fleet, warmup_seconds

logger = logging.getLogger(__name__)

# Event sink abstraction:
# Any function accepting an Event and returning None can be used.
# This decouples simulation logic from the output destination.
# This is an important software engineering concept called dependency decoupling 
# through dependency injection.
Sink = Callable[[Event], None]

ALLOWED_SPEEDS = (1, 5, 10)
DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "sim_config.yaml"
DEFAULT_KAFKA_CONFIG = DEFAULT_CONFIG.with_name("kafka_config.yaml")


class ControllerState(StrEnum):
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"


class SimulationController:
    """
    Initializes the simulation controller and its dependencies.

    Parameters:
        config: Simulation configuration containing fleet,
                route, demand and timing settings.
        sink: Function that receives generated events.
        sim_date: Optional date for the simulation.
        pace: Whether to wait between simulation ticks.
        clock: Clock function injected into event generation.
        sleep: Waiting function used to control simulation pacing.

    Initializes:
        RouteManager, PassengerSimulator, command queue,
        simulation clock and initial controller state.
    """
        
    def __init__(
        self,
        config: SimConfig,
        sink: Sink,
        sim_date: date | None = None,
        pace: bool = True,
        clock: Clock = wall_clock,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config
        self._sink = sink
        self._pace = pace
        self._clock = clock
        self._sleep = sleep
        self._live = pace and sim_date is None
        self._date = sim_date or date.today()
        self._multiplier = config.simulation.speed_multiplier
        self._tick_delta = timedelta(seconds=config.simulation.tick_seconds)
        route_ids = [route.gtfs_route_id for route in config.routes]
        self._routes = RouteManager(config.gtfs.processed_dir, route_ids)
        self._passengers = PassengerSimulator(config.demand, config.fleet)
        self._commands: queue.Queue[tuple[str, int | None]] = queue.Queue()

        self.state = ControllerState.IDLE
        self.sim_time = self._start_time()
        self.ticks = 0
        self.warmup_sec = warmup_seconds(config, self._routes)
        self._fleet: list[Bus] = []
        self._generator: EventGenerator
        self.injector: DefectInjector

    def _start_time(self) -> datetime:
        if self._live:
            return self._clock().astimezone(BENGALURU).replace(microsecond=0)
        return datetime.combine(self._date, self._config.simulation.start_time, UTC)

    # --- Commands (safe to call from another thread) ---

    def pause(self) -> None:
        self._commands.put(("pause", None))

    def resume(self) -> None:
        self._commands.put(("resume", None))

    def stop(self) -> None:
        self._commands.put(("stop", None))

    def reset(self) -> None:
        self._commands.put(("reset", None))

    def set_speed(self, multiplier: int) -> None:
        if self._live and multiplier != 1:
            raise ValueError("Live service runs at 1× only")
        if multiplier not in ALLOWED_SPEEDS:
            raise ValueError(f"speed must be one of {ALLOWED_SPEEDS}, got {multiplier}")
        self._commands.put(("speed", multiplier))

    # --- Main loop ---

    def start(self, max_ticks: int | None = None) -> None:
        """Run until `max_ticks` ticks are done or stop() is called. Blocks the caller."""
        if self.state in (ControllerState.RUNNING, ControllerState.PAUSED):
            raise RuntimeError("the simulation is already running")
        self._prepare()
        self.state = ControllerState.RUNNING
        try:
            while max_ticks is None or self.ticks < max_ticks:
                if not self._handle_commands():
                    break
                started = time.monotonic()
                self._tick()
                self._wait_for_next_tick(started)
            for event in self.injector.flush():
                self._sink(event)
        finally:
            self.state = ControllerState.STOPPED

    def _prepare(self) -> None:
        """Prepares a fresh simulation run.
        Resets simulation time and tick count, initializes the
        event generator and defect injector using the configured
        seed, and initializes the fleet through start_fleet().

        Called when the simulation starts and when a reset
        command is processed.
        """
        config = self._config
        seed = config.simulation.seed
        self.sim_time = self._start_time()
        self.ticks = 0
        # Spark deduplicates by event ID. A reset/restart must not reuse IDs.
        event_seed = secrets.randbits(64) if self._live else seed
        self._generator = EventGenerator(event_seed, config.fleet.total_capacity, self._clock)
        self.injector = DefectInjector(config.defects, seed, self._clock)

        self._fleet = start_fleet(config, self._routes, self._passengers, self.sim_time)
        logger.info("warm-up done: %d s simulated, %d buses ready", self.warmup_sec, len(self._fleet))

    # --- Simulation tick ---

    def _tick(self) -> None:
        """Executes one complete simulation tick.

        Processing sequence:
        1. Advance every bus by one simulation step.
        2. Generate events from bus movement results.
        3. Pass generated events through the defect injector.
        4. Send resulting events to the configured sink.
        5. Advance simulated time and increment the tick counter.

        This is the core repeated execution unit of the simulator."""

        if self._live:
            # Skip time spent paused/asleep without emitting a burst of old
            # ticks or treating the pause as a traffic delay.
            now = self._start_time()
            if now != self.sim_time:
                for bus in self._fleet:
                    bus.shift_schedule(now - self.sim_time)
                self.sim_time = now

        events: list[Event] = []
        for bus in self._fleet:
            result = bus.step(self.sim_time)
            if result is not None:
                events.extend(self._generator.events_for(result))
        for event in self.injector.process(events, self.sim_time):
            self._sink(event)
        self.sim_time += self._tick_delta
        self.ticks += 1

    def _handle_commands(self) -> bool:
        """Processes pending commands from the interactive command queue.

        Applies pause, resume, stop, reset and speed changes.
        While paused, waits for a command before allowing execution
        to continue.

        Returns:
            False when a stop command is received.
            True when simulation processing can continue.
        """
        while True:
            try:
                command, value = self._commands.get(block=self.state is ControllerState.PAUSED)
            except queue.Empty:
                return True
            if command == "stop":
                return False
            if command == "pause":
                self.state = ControllerState.PAUSED
            elif command == "resume":
                self.state = ControllerState.RUNNING
            elif command == "speed":
                self._multiplier = value
            elif command == "reset":
                self._prepare()  # a paused simulation stays paused after a reset

    def _wait_for_next_tick(self, started: float) -> None:
        if self._live:
            remaining = (self.sim_time - self._clock()).total_seconds()
            self._sleep(max(0.0, min(remaining, self._tick_delta.total_seconds())))
        elif self._pace:
            interval = self._config.simulation.tick_seconds / self._multiplier
            self._sleep(max(0.0, interval - (time.monotonic() - started)))


# --- Command line ---

def console_sink(event: Event) -> None:
    print(event.model_dump_json(), flush=True)


def _read_commands(controller: SimulationController) -> None:
    print("Commands: pause | resume | reset | stop", file=sys.stderr)
    for line in sys.stdin:
        parts = line.split()
        if not parts:
            continue
        if parts[0] in ("pause", "resume", "reset", "stop"):
            getattr(controller, parts[0])()
            if parts[0] == "stop":
                return
        else:
            print(f"Unknown command: {line.strip()}", file=sys.stderr)
    controller.stop()  # input ended


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the bus simulator.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--dry-run", action="store_true", help="print events to the console")
    where.add_argument("--publish", action="store_true", help="send events to Kafka (docker compose up -d first)")
    parser.add_argument("--kafka-config", type=Path, default=DEFAULT_KAFKA_CONFIG)
    parser.add_argument("--hours", type=float, help="hours to run (default: until stopped)")
    parser.add_argument("--no-wait", action="store_true", help="offline dry-run fixtures only")
    parser.add_argument("--interactive", action="store_true", help="read commands from the keyboard")
    parser.add_argument("--defects", action="store_true", help="turn on duplicate / late event injection")
    args = parser.parse_args(argv)
    if args.publish and args.no_wait:
        parser.error("Live publishing requires real-time pacing. Use --no-wait only with --dry-run.")

    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")

    config = load_config(args.config)
    if args.defects:
        config = config.model_copy(update={"defects": config.defects.model_copy(update={"enabled": True})})
    publisher = None
    sink: Sink = console_sink
    if args.publish:
        # Imported here so that a console dry run works without the Kafka library or a broker.
        from simulator.kafka_publisher import KafkaPublisher
        from simulator.models.kafka_config import load_kafka_config

        from simulator.kafka_publisher import PublishError

        publisher = KafkaPublisher(load_kafka_config(args.kafka_config))
        try:
            publisher.check_connection()
        except PublishError as error:
            logger.error("%s", error)
            return 1
        sink = publisher.publish
    controller = SimulationController(config, sink, pace=not args.no_wait)
    max_ticks = None if args.hours is None else round(args.hours * 3600 / config.simulation.tick_seconds)

    if args.interactive:
        threading.Thread(target=_read_commands, args=(controller,), daemon=True).start()
    exit_code = 0
    try:
        controller.start(max_ticks)
    except KeyboardInterrupt:
        logger.info("stopped by keyboard")
    except Exception as error:  # a Kafka failure must stop the run with a clear message, not a traceback
        if publisher is None:
            raise
        logger.error("stopping: %s", error)
        exit_code = 1
    if publisher is not None:
        try:
            print(publisher.close().format())
        except Exception as error:
            logger.error("not everything reached Kafka: %s", error)
            exit_code = 1
    logger.info("finished at simulated time %s after %d ticks", controller.sim_time, controller.ticks)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
