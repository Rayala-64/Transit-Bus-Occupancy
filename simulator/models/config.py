"""Validated configuration, loaded from config/sim_config.yaml.

Unknown keys are rejected so that a typo in the YAML fails at startup instead of
silently falling back to a default.
"""

from __future__ import annotations

from datetime import time
from pathlib import Path
from typing import Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    model_validator,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SimulationSettings(StrictModel):
    seed: int
    tick_seconds: PositiveInt
    start_time: time
    speed_multiplier: Literal[1, 5, 10]


class GtfsSettings(StrictModel):
    raw_dir: Path
    processed_dir: Path
    max_stop_snap_m: PositiveFloat


class RouteConfig(StrictModel):
    key: str = Field(pattern=r"^R[1-9]$")
    gtfs_route_id: str
    short_name: str


class FleetSettings(StrictModel):
    buses_per_route: PositiveInt
    total_capacity: PositiveInt
    seated_capacity: PositiveInt

    @model_validator(mode="after")
    def seats_fit_in_bus(self) -> FleetSettings:
        if self.seated_capacity > self.total_capacity:
            raise ValueError("seated_capacity cannot exceed total_capacity")
        return self


class SpeedSettings(StrictModel):
    peak_mean_kmph: PositiveFloat
    off_peak_mean_kmph: PositiveFloat
    sigma_kmph: NonNegativeFloat
    min_kmph: PositiveFloat
    max_kmph: PositiveFloat

    @model_validator(mode="after")
    def limits_are_ordered(self) -> SpeedSettings:
        if self.min_kmph > self.max_kmph:
            raise ValueError("min_kmph cannot exceed max_kmph")
        return self


class DwellSettings(StrictModel):
    min_sec: PositiveInt
    max_sec: PositiveInt
    sec_per_passenger: NonNegativeFloat

    @model_validator(mode="after")
    def limits_are_ordered(self) -> DwellSettings:
        if self.min_sec > self.max_sec:
            raise ValueError("min_sec cannot exceed max_sec")
        return self


class ScheduleSettings(StrictModel):
    free_flow_kmph: PositiveFloat
    nominal_dwell_sec: NonNegativeFloat
    delay_noise_sigma_sec: NonNegativeFloat


class TimePeriod(StrictModel):
    name: str
    start: time
    end: time
    multiplier: PositiveFloat
    is_peak: bool

    @model_validator(mode="after")
    def start_before_end(self) -> TimePeriod:
        if self.start >= self.end:
            raise ValueError(f"period {self.name!r}: start must be before end")
        return self


class StopBand(StrictModel):
    boarding: PositiveFloat
    alighting: PositiveFloat


class StopPositionMultipliers(StrictModel):
    origin: StopBand
    hub: StopBand
    destination: StopBand


class DemandSettings(StrictModel):
    lambda_base: PositiveFloat
    alighting_rate: PositiveFloat
    off_peak_multiplier: PositiveFloat
    time_periods: list[TimePeriod]
    stop_position: StopPositionMultipliers

    @model_validator(mode="after")
    def periods_do_not_overlap(self) -> DemandSettings:
        ordered = sorted(self.time_periods, key=lambda p: p.start)
        for earlier, later in zip(ordered, ordered[1:]):
            if later.start < earlier.end:
                raise ValueError(f"periods {earlier.name!r} and {later.name!r} overlap")
        return self


class CalibrationTargets(StrictModel):
    peak_mean_occupancy_pct: PositiveFloat
    off_peak_mean_occupancy_pct: PositiveFloat
    critical_share_pct: PositiveFloat
    tolerance_points: PositiveFloat


class DefectSettings(StrictModel):
    enabled: bool
    duplicate_rate: float = Field(ge=0, le=1)
    late_rate: float = Field(ge=0, le=1)
    late_min_sec: NonNegativeInt
    late_max_sec: NonNegativeInt
    very_late_rate: float = Field(ge=0, le=1)
    very_late_min_sec: NonNegativeInt
    very_late_max_sec: NonNegativeInt

    @model_validator(mode="after")
    def ranges_are_ordered(self) -> DefectSettings:
        if self.late_min_sec > self.late_max_sec:
            raise ValueError("late_min_sec cannot exceed late_max_sec")
        if self.very_late_min_sec > self.very_late_max_sec:
            raise ValueError("very_late_min_sec cannot exceed very_late_max_sec")
        return self


class SimConfig(StrictModel):
    simulation: SimulationSettings
    gtfs: GtfsSettings
    routes: list[RouteConfig] = Field(min_length=3, max_length=3)
    fleet: FleetSettings
    speed: SpeedSettings
    dwell: DwellSettings
    schedule: ScheduleSettings
    demand: DemandSettings
    calibration: CalibrationTargets
    defects: DefectSettings

    @model_validator(mode="after")
    def routes_are_unique(self) -> SimConfig:
        for field in ("key", "gtfs_route_id"):
            values = [getattr(route, field) for route in self.routes]
            if len(set(values)) != len(values):
                raise ValueError(f"duplicate route {field} in config")
        return self


def load_config(path: str | Path) -> SimConfig:
    """Load the YAML config. Relative data paths resolve against the project root."""
    config_path = Path(path).resolve()
    with config_path.open(encoding="utf-8") as handle:
        config = SimConfig.model_validate(yaml.safe_load(handle))

    project_root = config_path.parent.parent
    gtfs = config.gtfs.model_copy(
        update={
            "raw_dir": project_root / config.gtfs.raw_dir,
            "processed_dir": project_root / config.gtfs.processed_dir,
        }
    )
    return config.model_copy(update={"gtfs": gtfs})
