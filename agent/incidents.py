"""Remembers incidents, so that one problem is handled once."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .alerts import Problem

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    service TEXT NOT NULL,
    environment TEXT NOT NULL,
    method TEXT NOT NULL,
    route TEXT NOT NULL,
    error_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    traceparent TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    closed_at TEXT
);
-- The database itself refuses a second open incident for the same problem.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_per_problem
    ON incidents (key) WHERE status != 'closed';
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Incidents:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "incidents.db"
        self._run(lambda db: db.executescript(SCHEMA))

    def _run(self, work):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                return work(db)

    def seen_again(self, problem: Problem) -> int | None:
        """If the problem already has an open incident, note the time and return its ID."""
        row = self._run(
            lambda db: db.execute(
                """UPDATE incidents SET last_seen_at = ?
                   WHERE key = ? AND status != 'closed' RETURNING id""",
                (now(), problem.key),
            ).fetchone()
        )
        return row["id"] if row else None

    def open(self, problem: Problem, traceparent: str) -> int | None:
        """Save a new incident. Return None if another watcher saved it first."""
        time = now()
        row = self._run(
            lambda db: db.execute(
                """INSERT INTO incidents (key, title, service, environment, method, route,
                                          error_type, traceparent, opened_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT DO NOTHING RETURNING id""",
                (problem.key, str(problem), problem.service, problem.environment, problem.method,
                 problem.route, problem.error_type, traceparent, time, time),
            ).fetchone()
        )
        return row["id"] if row else None

    def close(self, incident_id: int) -> bool:
        """After this, the same problem opens a new incident."""
        return self._run(
            lambda db: db.execute(
                """UPDATE incidents SET status = 'closed', closed_at = ?
                   WHERE id = ? AND status != 'closed'""",
                (now(), incident_id),
            ).rowcount
        ) == 1

    def all(self) -> list[sqlite3.Row]:
        return self._run(lambda db: db.execute("SELECT * FROM incidents ORDER BY id").fetchall())
