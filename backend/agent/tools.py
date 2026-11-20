"""The assistant's tools: thin wrappers that give the service functions a name, a description and checked arguments.

The model sees only the name, the description and the argument fields below. Built per application (`make_tools`) so they
use the app's own database connection and route catalogue.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from backend.agent import service
from backend.agent.settings import AgentSettings
from backend.db import Database
from backend.schemas import RouteOut

logger = logging.getLogger(__name__)

PROPOSE_TOOL = "propose_fleet_intervention"


class CorridorArgs(BaseModel):
    route: str = Field(description="Route name or id, e.g. 'V-335E', '335E', '500-D', 'V-500CA'.")
    from_stop: str | None = Field(default=None, description="Stop where the passenger gets on (optional).")
    to_stop: str | None = Field(default=None, description="Stop where the passenger gets off (optional; give both or neither).")


class UpcomingArgs(BaseModel):
    route: str = Field(description="Route name or id.")
    stop: str = Field(description="The stop where the passenger waits, exactly as the user wrote it.")


class OccupancyArgs(BaseModel):
    vehicle_id: str | None = Field(default=None, description="One bus, e.g. 'BMTC_R1_07'.")
    route: str | None = Field(default=None, description="Or a whole route, to see its buses (use one of the two).")


class RouteArgs(BaseModel):
    route: str = Field(description="Route name or id.")


class AlertArgs(BaseModel):
    route: str | None = Field(default=None, description="Only alerts of this route; leave empty for all routes.")


class ProposeArgs(BaseModel):
    action_type: Literal["DISPATCH_RESERVE_BUS", "HOLD_AT_STOP_FOR_HEADWAY", "SHORT_TURN_BUS"]
    route: str = Field(description="Route name or id the action is for.")
    vehicle_id: str | None = Field(default=None, description="The bus to hold or turn back (needed for HOLD and SHORT_TURN).")
    stop: str | None = Field(default=None, description="The stop concerned (needed for HOLD_AT_STOP_FOR_HEADWAY).")
    rationale: str = Field(description="One or two sentences saying why, using only figures returned by the other tools.")


def make_tools(db: Database, catalog: list[RouteOut], settings: AgentSettings) -> dict[str, list[StructuredTool]]:
    """{'commuter': [...], 'operator': [...]}. The commuter specialist cannot see alerts or the proposal tool at all."""

    def corridor(route: str, from_stop: str | None = None, to_stop: str | None = None) -> dict[str, Any]:
        return service.route_corridor_info(db, catalog, route, from_stop, to_stop)

    def upcoming(route: str, stop: str) -> dict[str, Any]:
        return service.upcoming_buses_at_stop(db, catalog, route, stop)

    def occupancy(vehicle_id: str | None = None, route: str | None = None) -> dict[str, Any]:
        return service.occupancy_and_predictions(db, catalog, vehicle_id, route)

    def headway(route: str) -> dict[str, Any]:
        return service.headway_and_delays(db, catalog, route, settings.bunching_headway_sec, settings.gap_headway_sec)

    def alerts(route: str | None = None) -> dict[str, Any]:
        return service.active_alerts(db, catalog, route)

    def propose(action_type: str, route: str, rationale: str, vehicle_id: str | None = None, stop: str | None = None) -> dict[str, Any]:
        # Validation only. The graph pauses after this tool and a person decides; nothing is written here.
        result = service.check_proposal(db, catalog, action_type, route, vehicle_id, stop, rationale)
        if result["ok"]:
            result = {**result, "message": "Proposal recorded and waiting for a human decision. It has NOT been carried out."}
        return result

    corridor_tool = StructuredTool.from_function(
        corridor, name="get_route_corridor_info", args_schema=CorridorArgs,
        description="Describe a route: its two directions, how many buses run now, and (with from_stop and to_stop) which direction links the two stops and which buses are on that stretch.")
    upcoming_tool = StructuredTool.from_function(
        upcoming, name="compare_upcoming_buses_at_stop", args_schema=UpcomingArgs,
        description="The next buses to reach a stop on a route, nearest first (distance in stops): how full each is now, its forecast at its next stop, and which of them is least crowded.")
    occupancy_tool = StructuredTool.from_function(
        occupancy, name="analyze_occupancy_and_predictions", args_schema=OccupancyArgs,
        description="Load now, crowding level and forecast for one bus (with its recent stops and trend), or an overview of a whole route (counts per level, fullest buses, buses forecast to be very crowded).")
    headway_tool = StructuredTool.from_function(
        headway, name="analyze_headway_and_delays", args_schema=RouteArgs,
        description="Spacing between the buses of a route and lateness: lists bunched buses, service gaps and late buses using fixed limits.")
    alerts_tool = StructuredTool.from_function(
        alerts, name="get_active_operational_alerts", args_schema=AlertArgs,
        description="Recent overcrowding alerts (a bus reached 85 % or is forecast to), newest first, for one route or all.")
    propose_tool = StructuredTool.from_function(
        propose, name=PROPOSE_TOOL, args_schema=ProposeArgs,
        description="Propose an operational action for human approval (dispatch a reserve bus, hold a bus at a stop, or short-turn a bus). It does NOT carry the action out.")

    return {
        "commuter": [corridor_tool, upcoming_tool, occupancy_tool, headway_tool],
        "operator": [corridor_tool, upcoming_tool, occupancy_tool, headway_tool, alerts_tool, propose_tool],
    }
