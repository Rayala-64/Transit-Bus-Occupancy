"""Shared fixtures: a tiny GTFS feed that is small enough to check by hand."""

from __future__ import annotations

from pathlib import Path

import pytest


def pytest_addoption(parser):
    parser.addoption("--agent-eval", choices=["scripted", "gemini"], help="Execute the agent benchmark")
    parser.addoption("--eval-report", default="agent-evaluation-report.json", help="Benchmark JSON output")
    parser.addoption("--eval-pause", type=float, default=0, help="Seconds to wait before each Gemini request")

from simulator.models.config import RouteConfig

# A straight east-west road along latitude 13.0, with stops close to it.
MINI_FEED = {
    "routes.txt": """route_id,route_short_name,route_long_name
100,TEST-1,Alpha ⇔ Beta
""",
    "calendar.txt": """service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
1,1,1,1,1,1,1,1,20260101,20271231
""",
    "trips.txt": """route_id,service_id,trip_headsign,direction_id,shape_id,trip_id
100,1,Beta,0,S_UP,11
100,1,Beta,0,S_UP,12
100,1,Beta,0,S_UP,13
100,1,Alpha,1,S_DOWN,21
""",
    "stop_times.txt": """trip_id,arrival_time,departure_time,stop_id,stop_sequence
11,08:00:00,08:00:00,A,1
11,08:05:00,08:05:00,B,2
11,08:10:00,08:10:00,C,3
12,08:04:00,08:04:00,A,1
12,08:09:00,08:09:00,B,2
12,08:14:00,08:14:00,C,3
13,09:00:00,09:00:00,A,1
21,09:00:00,09:00:00,C2,1
21,09:05:00,09:05:00,B2,2
21,09:10:00,09:10:00,A,3
""",
    "stops.txt": """stop_id,stop_name,stop_lat,stop_lon
A,Alpha,13.0000,77.5000
B,Middle,13.0000,77.5050
C,Beta,13.0000,77.5100
C2,Beta Opposite,13.0001,77.5100
B2,Middle Opposite,13.0001,77.5050
""",
    "shapes.txt": """shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence,shape_dist_traveled
S_UP,13.0,77.5000,0,0
S_UP,13.0,77.5100,1,1083
S_DOWN,13.0001,77.5100,0,0
S_DOWN,13.0001,77.5100,1,0
S_DOWN,13.0,77.5000,2,1083
""",
}


@pytest.fixture
def mini_feed_dir(tmp_path: Path) -> Path:
    for name, content in MINI_FEED.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    return tmp_path


@pytest.fixture
def mini_route() -> RouteConfig:
    return RouteConfig(key="R1", gtfs_route_id="100", short_name="TEST-1")
