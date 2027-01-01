"""What the assistant's tools do, as plain functions over the database (no LangGraph or LLM in this file).

Every function returns a small dict that already contains the final wording of each fact ("load_level": "HIGH",
"delay": "2 min late"), so the language model only has to repeat what it is given. Numbers are rounded here, once.
The only function that writes is `record_decision` (the operator audit log); everything else only reads.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Any

from backend import queries
from backend.db import Database
from backend.eta import boarding_options
from backend.schemas import BusOut, DirectionOut, RouteOut, StopOut
from simulator.clock import BENGALURU

ACTION_TYPES = ("DISPATCH_RESERVE_BUS", "HOLD_AT_STOP_FOR_HEADWAY", "SHORT_TURN_BUS")
LEVEL_WORDS = {"LOW": "seats available", "MODERATE": "getting full", "HIGH": "very crowded"}
LATE_AFTER_SEC = 300  # a bus more than 5 minutes behind its timetable counts as late
MAX_CANDIDATES = 8


def norm(text: str) -> str:
    """Lower-case letters and digits only, so 'v-335e', '335E' and 'V 335E' compare equal."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


# ------------------------------------------------------------------ finding routes and stops by name
@dataclass(frozen=True)
class Match:
    """Either one thing was found (`item`), or several could be meant (`candidates`), or nothing matched (`suggestions`)."""

    item: Any = None
    candidates: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()


def resolve_route(catalog: list[RouteOut], text: str) -> Match:
    query = norm(text)
    if not query:
        return Match(suggestions=tuple(r.short_name for r in catalog))
    for route in catalog:
        if query in (norm(route.route_id), norm(route.short_name)):
            return Match(item=route)
    found = [r for r in catalog if query in norm(r.short_name) or (len(query) >= 4 and query in norm(r.long_name or ""))]
    if len(found) == 1:
        return Match(item=found[0])
    if found:
        return Match(candidates=tuple(r.short_name for r in found))
    return Match(suggestions=tuple(r.short_name for r in catalog))


def route_stop_names(route: RouteOut) -> list[str]:
    return sorted({s.name for d in route.directions for s in d.stops}, key=str.lower)


def resolve_stop(route: RouteOut, text: str) -> Match:
    """A stop of this route by name: exact (ignoring case and punctuation), else a unique partial match."""
    names = route_stop_names(route)
    query = norm(text)
    if not query:
        return Match(suggestions=tuple(names[:MAX_CANDIDATES]))
    exact = [n for n in names if norm(n) == query]
    if exact:
        return Match(item=exact[0])
    platforms = [n for n in names if norm(n.split(" - Platform ")[0]) == query]
    if len(platforms) == 1:
        return Match(item=platforms[0])
    partial = [n for n in names if query in norm(n)]
    if len(partial) == 1:
        return Match(item=partial[0])
    if partial:
        return Match(candidates=tuple(partial[:MAX_CANDIDATES]))
    return Match(suggestions=tuple(difflib.get_close_matches(text, names, n=5, cutoff=0.5)) or tuple(names[:5]))


def resolve_leg(route: RouteOut, from_name: str, to_name: str) -> tuple[DirectionOut, StopOut, StopOut] | None:
    """The direction in which From comes before To (same rule as the dashboard's resolveLeg)."""
    for direction in route.directions:
        start = next((s for s in direction.stops if s.name == from_name), None)
        if start is None:
            continue
        end = next((s for s in direction.stops if s.name == to_name and s.sequence > start.sequence), None)
        if end is not None:
            return direction, start, end
    return None


def headsign(route: RouteOut, direction_id: int) -> str | None:
    return next((d.headsign for d in route.directions if d.direction_id == direction_id), None)


# ------------------------------------------------------------------ wording
def delay_text(seconds: int) -> str:
    if abs(seconds) < 60:
        return "on time"
    minutes = round(abs(seconds) / 60)
    return f"{minutes} min late" if seconds > 0 else f"{minutes} min early"


def pct(value: float | None) -> int | None:
    return None if value is None else round(value)


def bus_summary(bus: BusOut, route: RouteOut | None = None, **extra: Any) -> dict[str, Any]:
    """One bus in the words the assistant may use. `load_pct` is None until the bus has reached a stop with a count."""
    summary: dict[str, Any] = {
        "vehicle_id": bus.vehicle_id,
        "route": bus.route_name,
        "heading_to": headsign(route, bus.direction_id) if route else None,
        "last_stop": bus.current_stop_name or bus.current_stop_id,
        "next_stop": bus.next_stop_name,
        "load_pct": pct(bus.occupancy_pct),
        "load_level": bus.crowding_level,
        "load_text": LEVEL_WORDS.get(bus.crowding_level or ""),
        "passengers": bus.current_occupancy,
        "capacity": bus.capacity,
        "forecast_pct": pct(bus.predicted_occupancy_pct),
        "forecast_level": bus.predicted_crowding_level,
        "forecast_stop": bus.predicted_next_stop_name,
        "delay": delay_text(bus.delay_sec),
        "speed_kmph": round(bus.speed_kmph),
        "status": bus.vehicle_status,
    }
    summary.update(extra)
    return summary


def failure(message: str, **more: Any) -> dict[str, Any]:
    return {"ok": False, "message": message, **more}


def route_problem(catalog: list[RouteOut], text: str) -> tuple[RouteOut | None, dict[str, Any] | None]:
    """(route, None) when found; (None, an error dict the model can show) when the name is unknown or ambiguous."""
    match = resolve_route(catalog, text)
    if match.item is not None:
        return match.item, None
    if match.candidates:
        return None, failure(f"'{text}' could mean several routes. Ask the user which one.", candidates=list(match.candidates))
    return None, failure(f"No route called '{text}'. Only these routes are monitored.", valid_routes=list(match.suggestions))


def stop_problem(route: RouteOut, text: str) -> tuple[str | None, dict[str, Any] | None]:
    match = resolve_stop(route, text)
    if match.item is not None:
        return match.item, None
    if match.candidates:
        return None, failure(f"'{text}' matches several stops on {route.short_name}. Ask the user which one.", candidates=list(match.candidates))
    return None, failure(f"No stop called '{text}' on {route.short_name}.", suggestions=list(match.suggestions))


def live_buses(db: Database, route: RouteOut) -> list[BusOut]:
    return [b for b in queries.fleet_snapshot(db, route.route_id) if b.vehicle_status != "COMPLETED"]


# ------------------------------------------------------------------ the read-only tools
def route_corridor_info(db: Database, catalog: list[RouteOut], route_text: str, from_stop: str | None = None, to_stop: str | None = None) -> dict[str, Any]:
    route, problem = route_problem(catalog, route_text)
    if problem:
        return problem
    assert route is not None
    buses = live_buses(db, route)
    info: dict[str, Any] = {
        "ok": True, "route": route.short_name, "route_name": route.long_name,
        "directions": [
            {"heading_to": d.headsign, "stops": len(d.stops), "first_stop": d.stops[0].name, "last_stop": d.stops[-1].name,
             "buses_now": sum(1 for b in buses if b.direction_id == d.direction_id)}
            for d in route.directions],
        "buses_now": len(buses),
    }
    if from_stop is None and to_stop is None:
        return info
    if from_stop is None or to_stop is None:
        return failure("Give both the stop where the user gets on and the stop where they get off.", **info)
    start_name, problem = stop_problem(route, from_stop)
    if problem:
        return problem
    end_name, problem = stop_problem(route, to_stop)
    if problem:
        return problem
    assert start_name and end_name
    leg = resolve_leg(route, start_name, end_name)
    if leg is None:
        return failure(f"On {route.short_name} no bus goes from {start_name} to {end_name} in one direction (try the other way round).", **info)
    direction, start, end = leg
    on_leg = [b for b in buses if b.direction_id == direction.direction_id and start.sequence <= b.stop_sequence <= end.sequence]
    info.update({
        "from_stop": start.name, "to_stop": end.name, "heading_to": direction.headsign,
        "stops_between": end.sequence - start.sequence, "stops_on_trip": [s.name for s in direction.stops if start.sequence <= s.sequence <= end.sequence],
        "buses_on_stretch": [bus_summary(b, route) for b in on_leg],
    })
    return info


def upcoming_buses_at_stop(db: Database, catalog: list[RouteOut], route_text: str, stop_text: str, count: int = 3) -> dict[str, Any]:
    """Return the same boarding options and estimated waits as the trip API."""
    route, problem = route_problem(catalog, route_text)
    if problem:
        return problem
    assert route is not None
    stop_name, problem = stop_problem(route, stop_text)
    if problem:
        return problem
    snapshot = queries.boarding_snapshot(db, route.route_id)
    result: list[dict[str, Any]] = []
    for direction in route.directions:
        # The last stop is for alighting. Its return service boards in the other direction.
        stop = next((s for s in direction.stops[:-1] if s.name == stop_name), None)
        if stop is None:
            continue
        options = boarding_options(route, direction, stop, *snapshot, max(1, min(count, 5))) if snapshot else []
        listed = []
        for option in options:
            bus = option.bus
            if option.boarding_status == "turnaround":
                # The incoming load belongs to a different trip.
                summary = {"vehicle_id": bus.vehicle_id, "heading_to": direction.headsign,
                           "load_pct": None, "forecast_pct": None, "load_text": "Outbound crowding unknown"}
            else:
                summary = bus_summary(bus, route)
            summary.update(stops_away=option.stops_away, eta_minutes=option.eta_minutes,
                           boarding_status=option.boarding_status)
            listed.append(summary)
        result.append({"heading_to": direction.headsign, "stop_number_in_route": stop.sequence, "buses": listed, "least_crowded": least_crowded(listed)})
    if not result:
        return failure(f"{stop_name} is an alighting stop. Please specify the outbound boarding stop.")
    return {"ok": True, "route": route.short_name, "stop": stop_name, "directions": result,
            "note": "eta_minutes estimates minutes until boarding, including any terminal break."}


def least_crowded(buses: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Decided here so the model does not have to compare numbers: by forecast at the next stop, else by load now."""
    for key, basis in (("forecast_pct", "forecast at its next stop"), ("load_pct", "load now")):
        known = [b for b in buses if b[key] is not None]
        if len(known) >= 2:
            best = min(known, key=lambda b: (b[key], b["stops_away"] if "stops_away" in b else 0))
            return {"vehicle_id": best["vehicle_id"], "basis": basis, "value_pct": best[key]}
    return None


def occupancy_and_predictions(db: Database, catalog: list[RouteOut], vehicle_id: str | None = None, route_text: str | None = None) -> dict[str, Any]:
    if vehicle_id:
        detail = queries.vehicle_detail(db, vehicle_id.strip().upper())
        if detail is None:
            return failure(f"No data for bus {vehicle_id}. Bus ids look like BMTC_R1_07.")
        route = next((r for r in catalog if r.route_id == detail.bus.route_id), None)
        recent = [{"stop": p.stop_name or p.stop_id, "load_pct": pct(p.occupancy_pct)} for p in detail.occupancy_history[-5:]]
        loads = [r["load_pct"] for r in recent]
        trend = "not enough stops yet" if len(loads) < 3 else "rising" if loads[-1] - loads[-3] >= 5 else "falling" if loads[-3] - loads[-1] >= 5 else "steady"
        return {"ok": True, "bus": bus_summary(detail.bus, route), "recent_stops": recent, "trend": trend}
    if not route_text:
        return failure("Give a bus id or a route.")
    route, problem = route_problem(catalog, route_text)
    if problem:
        return problem
    assert route is not None
    buses = sorted(live_buses(db, route), key=lambda b: -(b.occupancy_pct if b.occupancy_pct is not None else -1))
    summaries = [bus_summary(b, route) for b in buses]
    counts = {level: sum(1 for b in buses if b.crowding_level == level) for level in ("LOW", "MODERATE", "HIGH")}
    return {
        "ok": True, "route": route.short_name, "buses_now": len(buses), "buses_by_level": counts,
        "no_count_yet": sum(1 for b in buses if b.crowding_level is None),
        "fullest_buses": summaries[:5],
        "forecast_very_crowded": [s for s in summaries if s["forecast_level"] == "HIGH"][:5],
    }


def headway_and_delays(db: Database, catalog: list[RouteOut], route_text: str, bunching_sec: int, gap_sec: int) -> dict[str, Any]:
    """Spacing between buses (headway, seconds, measured when a bus reaches a stop) and lateness, with the flags decided here."""
    route, problem = route_problem(catalog, route_text)
    if problem:
        return problem
    assert route is not None
    buses = live_buses(db, route)
    rows, bunched, gaps, late = [], [], [], []
    for bus in buses:
        row = {"vehicle_id": bus.vehicle_id, "last_stop": bus.current_stop_name or bus.current_stop_id, "headway_sec": None if bus.headway_sec is None else round(bus.headway_sec),
               "delay": delay_text(bus.delay_sec)}
        rows.append(row)
        if bus.headway_sec is not None and bus.headway_sec < bunching_sec:
            bunched.append(row)
        if bus.headway_sec is not None and bus.headway_sec > gap_sec:
            gaps.append(row)
        if bus.delay_sec > LATE_AFTER_SEC:
            late.append(row)
    return {
        "ok": True, "route": route.short_name, "buses_now": len(buses),
        "bunching_below_sec": bunching_sec, "gap_above_sec": gap_sec,
        "bunched": bunched, "service_gaps": gaps, "late_buses": late,
        "headway_unknown": sum(1 for r in rows if r["headway_sec"] is None),
        "note": "Headway is the time since the previous bus of the route reached the same stop; it is unknown when no earlier bus has been seen there.",
    }


def active_alerts(db: Database, catalog: list[RouteOut], route_text: str | None = None, limit: int = 10) -> dict[str, Any]:
    route_id = None
    if route_text:
        route, problem = route_problem(catalog, route_text)
        if problem:
            return problem
        assert route is not None
        route_id = route.route_id
    alerts = queries.recent_alerts(db, max(1, min(limit, 30)), route_id)
    return {
        "ok": True, "count": len(alerts), "route": route_text or "all routes",
        "alerts": [{"vehicle_id": a.vehicle_id, "route": a.route_name, "stop": a.stop_name or a.stop_id, "kind": a.alert_type,
                    "load_pct": pct(a.occupancy_pct), "forecast_pct": pct(a.predicted_occupancy_pct), "time": a.created_at.astimezone(BENGALURU).strftime("%H:%M"),
                    "message": a.message} for a in alerts],
        "note": "Alert times are in Bengaluru local time (IST).",
    }


# ------------------------------------------------------------------ the one action that needs a human
def check_proposal(db: Database, catalog: list[RouteOut], action_type: str, route_text: str, vehicle_id: str | None,
                   stop_text: str | None, rationale: str) -> dict[str, Any]:
    """Validate a proposed intervention and return it in a normalised form. Nothing is executed here."""
    if action_type not in ACTION_TYPES:
        return failure(f"Unknown action. Use one of: {', '.join(ACTION_TYPES)}.")
    reason = (rationale or "").strip()
    if len(reason) < 10:
        return failure("Give a rationale of at least a sentence, based on the data you retrieved.")
    route, problem = route_problem(catalog, route_text)
    if problem:
        return problem
    assert route is not None
    vehicle = None
    if vehicle_id:
        vehicle = vehicle_id.strip().upper()
        if not any(b.vehicle_id == vehicle for b in live_buses(db, route)):
            return failure(f"Bus {vehicle} is not currently running on {route.short_name}.")
    stop_id = stop_name = None
    if stop_text:
        stop_name, problem = stop_problem(route, stop_text)
        if problem:
            return problem
        stop_id = next(s.stop_id for d in route.directions for s in d.stops if s.name == stop_name)
    if action_type == "SHORT_TURN_BUS" and vehicle is None:
        return failure("A short turn needs the bus to turn back (vehicle_id).")
    if action_type == "HOLD_AT_STOP_FOR_HEADWAY" and (vehicle is None or stop_id is None):
        return failure("Holding a bus needs both the bus (vehicle_id) and the stop.")
    return {"ok": True, "pending_action": {
        "action_type": action_type, "route_id": route.route_id, "route_name": route.short_name, "target_vehicle_id": vehicle,
        "target_stop_id": stop_id, "target_stop_name": stop_name, "rationale": reason[:400]}}


INSERT_ACTION_SQL = """
    INSERT INTO operator_actions (sim_time, status, action_type, route_id, target_vehicle_id, target_stop_id, rationale, thread_id)
    VALUES ((SELECT MAX(event_timestamp) FROM vehicle_telemetry), %(status)s, %(action_type)s, %(route_id)s,
            %(target_vehicle_id)s, %(target_stop_id)s, %(rationale)s, %(thread_id)s)
    RETURNING action_id, decided_at, sim_time
"""
ACTIONS_SQL = """
    SELECT a.action_id, a.decided_at, a.sim_time, a.status, a.action_type, a.route_id, r.route_short_name AS route_name,
           a.target_vehicle_id, a.target_stop_id, s.stop_name AS target_stop_name, a.rationale
    FROM operator_actions a
    LEFT JOIN gtfs_routes r ON r.route_id = a.route_id
    LEFT JOIN gtfs_stops s ON s.stop_id = a.target_stop_id
    ORDER BY a.decided_at DESC, a.action_id DESC LIMIT %(limit)s
"""


def record_decision(db: Database, decision: str, pending_action: dict[str, Any], thread_id: str) -> dict[str, Any]:
    """Write the operator's decision to the audit log. `decision` is 'approve' or 'reject'. Returns the new row's id."""
    status = {"approve": "APPROVED", "reject": "REJECTED"}[decision]
    row = db.insert_returning(INSERT_ACTION_SQL, {
        "status": status, "action_type": pending_action["action_type"], "route_id": pending_action["route_id"],
        "target_vehicle_id": pending_action.get("target_vehicle_id"), "target_stop_id": pending_action.get("target_stop_id"),
        "rationale": pending_action["rationale"], "thread_id": thread_id})
    return {"action_id": row["action_id"], "status": status, "decided_at": row["decided_at"]}


def recent_actions(db: Database, limit: int = 20) -> list[dict[str, Any]]:
    return db.fetch_all(ACTIONS_SQL, {"limit": max(1, min(limit, 100))})
