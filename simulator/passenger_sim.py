"""Passenger boarding and alighting at one stop.

Rule that must always hold:  O(t) = O(t-1) + Boarding - Alighting,  0 <= O(t) <= capacity.

Order of events at a stop (like a real bus):
  1. Alighting first: A = min(Poisson(alpha * O(t-1) * M_stop_alight), O(t-1))
  2. Boarding second: B = min(Poisson(lambda_base * M_time * M_stop_board), room left)
  3. At the last stop of a leg everyone gets off and nobody boards (occupancy 0).

The random generator is passed in (one per bus), so results depend only on the
seed, never on the order buses are processed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time

import numpy as np

from simulator.models.config import DemandSettings, FleetSettings


@dataclass(frozen=True)
class StopResult:
    boarding: int
    alighting: int
    occupancy: int  # O(t)
    seated: int
    standing: int
    available: int


class PassengerSimulator:
    def __init__(self, demand: DemandSettings, fleet: FleetSettings) -> None:
        self._demand = demand
        self._capacity = fleet.total_capacity
        self._seats = fleet.seated_capacity
        self._periods = sorted(demand.time_periods, key=lambda p: p.start)

    def time_multiplier(self, clock: time) -> float:
        """Demand multiplier for the time of day (off-peak value outside all periods)."""
        for period in self._periods:
            if period.start <= clock < period.end:
                return period.multiplier
        return self._demand.off_peak_multiplier

    def is_peak(self, clock: time) -> bool:
        return any(p.is_peak and p.start <= clock < p.end for p in self._periods)

    def stop_event(
        self,
        rng: np.random.Generator,
        previous_occupancy: int,
        clock: time,
        band: str,
        is_last_stop: bool,
    ) -> StopResult:
        """Simulate one stop visit and return the counts and new occupancy."""
        if not 0 <= previous_occupancy <= self._capacity:
            raise ValueError(f"previous_occupancy {previous_occupancy} is outside 0..{self._capacity}")
        multipliers = getattr(self._demand.stop_position, band)

        if is_last_stop:
            alighting, boarding = previous_occupancy, 0
        else:
            raw_alight = rng.poisson(self._demand.alighting_rate * previous_occupancy * multipliers.alighting)
            alighting = min(int(raw_alight), previous_occupancy)
            room = self._capacity - (previous_occupancy - alighting)
            raw_board = rng.poisson(self._demand.lambda_base * self.time_multiplier(clock) * multipliers.boarding)
            boarding = min(int(raw_board), room)

        occupancy = previous_occupancy + boarding - alighting
        seated = min(occupancy, self._seats)
        return StopResult(
            boarding=boarding,
            alighting=alighting,
            occupancy=occupancy,
            seated=seated,
            standing=occupancy - seated,
            available=self._capacity - occupancy,
        )
