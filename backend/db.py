"""Read-only database access for the API: a small connection pool and one helper that returns rows as dicts.

Endpoints are plain `def` functions, so FastAPI runs them in its thread pool and a blocking psycopg2 call is fine.
The pool is passed in (not global) so tests can hand the API a connection that points at a throw-away schema.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Protocol

import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from backend.settings import ApiSettings
from simulator.models.pipeline_config import database_password

logger = logging.getLogger(__name__)


class DatabaseUnavailable(RuntimeError):
    """The database cannot be reached (the API answers 503 instead of crashing)."""


class ConnectionSource(Protocol):
    def getconn(self) -> Any: ...
    def putconn(self, conn: Any) -> None: ...
    def closeall(self) -> None: ...


class Database:
    """Runs read queries. `source` is a psycopg2 pool in production and a one-connection stand-in in tests."""

    def __init__(self, source: ConnectionSource) -> None:
        self._source = source

    @classmethod
    def from_settings(cls, settings: ApiSettings) -> Database:
        kwargs = settings.pipeline.database.connection_kwargs(database_password())
        # minconn=0 style: the pool opens connections only when asked, so the API can start while the database is down.
        return cls(LazyPool(settings.pool_max_connections, kwargs))

    def fetch_all(self, query: str, params: tuple | dict | None = None) -> list[dict[str, Any]]:
        conn = self._acquire()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(query, params)
                return [dict(row) for row in cursor.fetchall()]
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as error:
            conn.close()  # a broken connection must not go back into the pool
            raise DatabaseUnavailable(str(error).strip()) from error
        finally:
            try:
                if not conn.closed:
                    conn.rollback()  # reads only: never leave a transaction open
            finally:
                self._source.putconn(conn)

    def insert_returning(self, query: str, params: tuple | dict) -> dict[str, Any]:
        """Run ONE INSERT ... RETURNING and commit it. This is the API's only write path: it exists for the operator
        audit log (Phase 5) and is called from nowhere else. Spark writes every other table."""
        conn = self._acquire()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(query, params)
                row = dict(cursor.fetchone())
            conn.commit()
            return row
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as error:
            conn.close()
            raise DatabaseUnavailable(str(error).strip()) from error
        finally:
            try:
                if not conn.closed:
                    conn.rollback()  # a no-op after a commit; undoes a failed statement
            finally:
                self._source.putconn(conn)

    def fetch_one(self, query: str, params: tuple | dict | None = None) -> dict[str, Any] | None:
        rows = self.fetch_all(query, params)
        return rows[0] if rows else None

    def ping(self) -> bool:
        try:
            self.fetch_one("SELECT 1 AS ok")
            return True
        except DatabaseUnavailable:
            return False

    def close(self) -> None:
        self._source.closeall()

    def _acquire(self):
        try:
            return self._source.getconn()
        except (psycopg2.OperationalError, psycopg2.pool.PoolError) as error:
            raise DatabaseUnavailable(str(error).strip()) from error


class LazyPool:
    """A ThreadedConnectionPool that is created on first use, and again after a failure, so a database that
    starts later (or restarts during a demo) is picked up without restarting the API."""

    def __init__(self, maxconn: int, kwargs: dict[str, Any]) -> None:
        self._maxconn, self._kwargs = maxconn, kwargs
        self._pool: ThreadedConnectionPool | None = None
        self._lock = threading.Lock()

    def getconn(self):
        with self._lock:
            if self._pool is None:
                self._pool = ThreadedConnectionPool(1, self._maxconn, **self._kwargs)  # raises OperationalError if down
            pool = self._pool
        conn = pool.getconn()
        if conn.closed:  # the database restarted while the connection sat idle
            pool.putconn(conn, close=True)
            conn = pool.getconn()
        return conn

    def putconn(self, conn) -> None:
        with self._lock:
            pool = self._pool
        if pool is not None:
            pool.putconn(conn, close=bool(conn.closed))

    def closeall(self) -> None:
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.closeall()
