"""FastAPI dependencies: the objects created at start-up (database, route catalogue) handed to each endpoint."""

from __future__ import annotations

from fastapi import Request

from backend.catalog import RouteCatalog
from backend.db import Database


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_catalog(request: Request) -> RouteCatalog:
    return request.app.state.catalog
