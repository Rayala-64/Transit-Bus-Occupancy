"""The static route network, loaded once and kept in memory (it never changes while the API runs)."""

from __future__ import annotations

import threading

from backend.db import Database
from backend.queries import load_route_catalog
from backend.schemas import RouteOut


class RouteCatalog:
    """Loads lazily on first use and retries after a failure, so the API can start before the database does."""

    def __init__(self) -> None:
        self._routes: list[RouteOut] | None = None
        self._lock = threading.Lock()

    def get(self, db: Database) -> list[RouteOut]:
        with self._lock:
            if self._routes is None:
                routes = load_route_catalog(db)  # raises DatabaseUnavailable if the database is down: nothing is cached
                if not routes:
                    raise LookupError("no routes in the database; run: python -m db.gtfs_reference")
                self._routes = routes
            return self._routes
