"""Remembers incidents, so that one problem is handled once.

Status: open -> investigating -> ready_for_fix, reported or failed
        ready_for_fix -> fixing -> fix_ready or failed
        any of these -> closed
"""

import json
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
    closed_at TEXT,
    spent_usd REAL NOT NULL DEFAULT 0,
    report TEXT,
    fix TEXT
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
        self._run(self._prepare)

    def _run(self, work):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                return work(db)

    @staticmethod
    def _prepare(db) -> None:
        db.executescript(SCHEMA)
        # Databases made before the DevOps agent existed lack these columns.
        columns = {row["name"] for row in db.execute("PRAGMA table_info(incidents)")}
        if "spent_usd" not in columns:
            db.execute("ALTER TABLE incidents ADD COLUMN spent_usd REAL NOT NULL DEFAULT 0")
        if "report" not in columns:
            db.execute("ALTER TABLE incidents ADD COLUMN report TEXT")
        if "fix" not in columns:
            db.execute("ALTER TABLE incidents ADD COLUMN fix TEXT")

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

    def claim(self, incident_id: int, new_status: str, allowed: tuple[str, ...]) -> sqlite3.Row | None:
        """Start work on an incident. Only one caller can claim it."""
        marks = ", ".join("?" * len(allowed))
        return self._run(
            lambda db: db.execute(
                f"UPDATE incidents SET status = ? WHERE id = ? AND status IN ({marks}) RETURNING *",
                (new_status, incident_id, *allowed),
            ).fetchone()
        )

    def add_cost(self, incident_id: int, usd: float) -> None:
        """Save the cost at once, so that stopping the program can't lose it."""
        self._run(lambda db: db.execute(
            "UPDATE incidents SET spent_usd = spent_usd + ? WHERE id = ?", (usd, incident_id)
        ))

    def finish_fix(self, incident_id: int, status: str, fix: dict | None) -> None:
        self._run(lambda db: db.execute(
            "UPDATE incidents SET status = ?, fix = COALESCE(?, fix) WHERE id = ?",
            (status, json.dumps(fix) if fix else None, incident_id),
        ))

    def finish(self, incident_id: int, status: str, spent_usd: float, report: dict | None) -> None:
        self._run(
            lambda db: db.execute(
                """UPDATE incidents SET status = ?, spent_usd = spent_usd + ?,
                                        report = COALESCE(?, report) WHERE id = ?""",
                (status, spent_usd, json.dumps(report) if report else None, incident_id),
            )
        )

    def with_status(self, status: str) -> list[int]:
        rows = self._run(
            lambda db: db.execute(
                "SELECT id FROM incidents WHERE status = ? ORDER BY id", (status,)
            ).fetchall()
        )
        return [row["id"] for row in rows]

    def release_unfinished(self) -> list[int]:
        """Mark work that a stopped program left behind. It isn't retried."""
        rows = self._run(
            lambda db: db.execute(
                "UPDATE incidents SET status = 'failed' WHERE status IN ('investigating', 'fixing') RETURNING id"
            ).fetchall()
        )
        return [row["id"] for row in rows]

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
