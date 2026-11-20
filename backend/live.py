"""The live bridge: one background poller reads the database about once a second and pushes only what changed to every
connected dashboard over WebSocket (Phase 4 amendment A6: GPS exists only in the database, so one source covers it all).

Frames are JSON  {"v": 1, "type": ..., "data": ...}  with these types:
  SNAPSHOT      sent once to a client when it connects: all buses, the latest alerts, and the pipeline status
  FLEET_UPDATE  {"buses": [changed buses], "removed": [vehicle ids that left the live list]}
  NEW_ALERT     one alert, sent once (de-duplicated by alert_id)
  STATUS        every few seconds and whenever the database goes down or comes back (doubles as a heartbeat)
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket
from starlette.concurrency import run_in_threadpool

from backend import queries
from backend.db import Database, DatabaseUnavailable

logger = logging.getLogger(__name__)

FRAME_VERSION = 1
SNAPSHOT_ALERTS = 20
ALERT_WINDOW = 50  # how many recent alerts each poll looks at to find new ones
SEND_TIMEOUT_SEC = 2.0  # one slow browser must not hold up the others


def frame(frame_type: str, data: Any) -> dict:
    return {"v": FRAME_VERSION, "type": frame_type, "data": data}


def diff_fleet(previous: dict[str, dict], buses: list[dict]) -> tuple[list[dict], list[str]]:
    """(buses that are new or changed, ids that disappeared). Pure function: easy to test."""
    current = {bus["vehicle_id"]: bus for bus in buses}
    changed = [bus for vehicle_id, bus in current.items() if previous.get(vehicle_id) != bus]
    removed = [vehicle_id for vehicle_id in previous if vehicle_id not in current]
    return changed, removed


def fresh_alerts(seen: set[str], alerts_newest_first: list[dict]) -> list[dict]:
    """Alerts not sent before, oldest first (so the feed receives them in the order they happened)."""
    return [alert for alert in reversed(alerts_newest_first) if alert["alert_id"] not in seen]


@dataclass
class LiveState:
    buses: dict[str, dict] = field(default_factory=dict)
    alerts: list[dict] = field(default_factory=list)  # newest first
    seen_alert_ids: set[str] = field(default_factory=set)
    latest_event_time: str | None = None
    db_up: bool = True
    ready: bool = False  # becomes True after the first successful poll
    last_data_change: float = field(default_factory=time.monotonic)


class ConnectionManager:
    """The connected browsers. A failed or slow client is dropped; the others are unaffected."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket, first_frame: dict) -> None:
        await websocket.accept()
        await websocket.send_json(first_frame)
        self.clients.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self.clients.discard(websocket)

    async def broadcast(self, payload: dict) -> None:
        clients = list(self.clients)
        results = await asyncio.gather(*(self._send(client, payload) for client in clients))
        for client, ok in zip(clients, results):
            if not ok:
                self.disconnect(client)

    @staticmethod
    async def _send(websocket: WebSocket, payload: dict) -> bool:
        try:
            await asyncio.wait_for(websocket.send_json(payload), timeout=SEND_TIMEOUT_SEC)
            return True
        except Exception as error:  # closed, reset, or too slow
            logger.info("dropping a WebSocket client: %s", type(error).__name__)
            return False


class LivePoller:
    def __init__(self, db: Database, poll_seconds: float, status_every_seconds: float) -> None:
        self.db, self.poll_seconds, self.status_every = db, poll_seconds, status_every_seconds
        self.manager = ConnectionManager()
        self.state = LiveState()
        self._last_status = 0.0

    # ------------------------------------------------------------ frames
    def status_data(self) -> dict:
        state = self.state
        return {
            "db": "up" if state.db_up else "down",
            "buses_reporting": len(state.buses),
            "latest_event_time": state.latest_event_time,
            "data_age_sec": round(time.monotonic() - state.last_data_change, 1),  # wall time since the database last got new events
            "clients": len(self.manager.clients),
            "server_time": datetime.now(UTC).isoformat(),
        }

    def snapshot_frame(self) -> dict:
        state = self.state
        return frame("SNAPSHOT", {
            "buses": list(state.buses.values()), "alerts": state.alerts[:SNAPSHOT_ALERTS], "status": self.status_data()})

    # ------------------------------------------------------------ polling
    def read_database(self) -> tuple[list[dict], list[dict], str | None]:
        """Blocking: runs in a worker thread."""
        buses = [bus.model_dump(mode="json") for bus in queries.fleet_snapshot(self.db)]
        alerts = [alert.model_dump(mode="json") for alert in queries.recent_alerts(self.db, ALERT_WINDOW)]
        latest = queries.latest_event_time(self.db)
        return buses, alerts, latest.isoformat() if latest else None

    async def poll_once(self) -> None:
        state = self.state
        try:
            buses, alerts, latest = await run_in_threadpool(self.read_database)
        except DatabaseUnavailable as error:
            if state.db_up:
                logger.warning("live poller: database unavailable (%s)", error)
            just_went_down = state.db_up
            state.db_up = False
            if just_went_down or time.monotonic() - self._last_status >= self.status_every:
                await self.send_status()  # keep the heartbeat going so a dashboard that connects now still learns the truth
            return
        went_down = not state.db_up
        state.db_up = True

        changed, removed = diff_fleet(state.buses, buses)
        new_alerts = fresh_alerts(state.seen_alert_ids, alerts) if state.ready else []
        if latest != state.latest_event_time:
            state.last_data_change = time.monotonic()
        state.buses = {bus["vehicle_id"]: bus for bus in buses}
        state.alerts = alerts
        state.seen_alert_ids = {alert["alert_id"] for alert in alerts}
        state.latest_event_time = latest
        state.ready = True

        if changed or removed:
            await self.manager.broadcast(frame("FLEET_UPDATE", {"buses": changed, "removed": removed}))
        for alert in new_alerts:
            await self.manager.broadcast(frame("NEW_ALERT", alert))
        if went_down or time.monotonic() - self._last_status >= self.status_every:
            await self.send_status()

    async def send_status(self) -> None:
        self._last_status = time.monotonic()
        await self.manager.broadcast(frame("STATUS", self.status_data()))

    async def run(self) -> None:
        """Poll forever. A failed poll is logged and retried; it never ends the loop."""
        while True:
            started = time.monotonic()
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("live poller: unexpected error (will retry)")
            await asyncio.sleep(max(0.0, self.poll_seconds - (time.monotonic() - started)))
