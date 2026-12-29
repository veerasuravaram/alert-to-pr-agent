"""Remembers incidents, so that one problem is handled once.

Status: open -> investigating -> ready_for_fix, unclear, reported or failed
        unclear -> looking_deeper -> ready_for_fix or reported
        ready_for_fix -> fixing -> fix_ready or failed
        fix_ready -> opening_pr -> pr_open
        pr_open -> releasing -> deployed, rolled_back or failed
        pr_open -> rejected, if you close the pull request
        deployed -> closed, or failed if the alert is still on after 10 minutes
        open -> pr_open, if GitHub already has a pull request for the problem
        any of these -> closed
"""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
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
    fix TEXT,
    pr_url TEXT,
    pr_number INTEGER,
    pr_commit TEXT,
    decision TEXT,
    deployed_at TEXT
);
CREATE TABLE IF NOT EXISTS costs (
    at TEXT NOT NULL,
    incident_id INTEGER NOT NULL,
    usd REAL NOT NULL
);
-- The database itself refuses a second open incident for the same problem.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_per_problem
    ON incidents (key) WHERE status != 'closed';
"""


IN_PROGRESS = ("investigating", "looking_deeper", "fixing", "opening_pr", "releasing")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Incidents:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "incidents.db"
        self.claimed: set[int] = set()  # What this program itself has worked on.
        self._run(self._prepare)

    def _run(self, work):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                return work(db)

    @staticmethod
    def _prepare(db) -> None:
        db.executescript(SCHEMA)
        # Older databases lack these columns.
        columns = {row["name"] for row in db.execute("PRAGMA table_info(incidents)")}
        for name, kind in (
            ("spent_usd", "REAL NOT NULL DEFAULT 0"), ("report", "TEXT"), ("fix", "TEXT"),
            ("pr_url", "TEXT"), ("pr_number", "INTEGER"), ("pr_commit", "TEXT"),
            ("decision", "TEXT"), ("deployed_at", "TEXT"),
        ):
            if name not in columns:
                db.execute(f"ALTER TABLE incidents ADD COLUMN {name} {kind}")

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
        row = self._run(
            lambda db: db.execute(
                f"UPDATE incidents SET status = ? WHERE id = ? AND status IN ({marks}) RETURNING *",
                (new_status, incident_id, *allowed),
            ).fetchone()
        )
        if row:
            self.claimed.add(incident_id)
        return row

    def add_cost(self, incident_id: int, usd: float) -> None:
        """Save the cost at once, so that stopping the program can't lose it."""
        def work(db):
            db.execute("UPDATE incidents SET spent_usd = spent_usd + ? WHERE id = ?", (usd, incident_id))
            db.execute("INSERT INTO costs VALUES (?, ?, ?)", (now(), incident_id, usd))
        self._run(work)

    def spent_in_a_day(self) -> float:
        since = (datetime.now(UTC) - timedelta(hours=24)).isoformat(timespec="seconds")
        return self._run(lambda db: db.execute(
            "SELECT COALESCE(SUM(usd), 0) FROM costs WHERE at > ?", (since,)
        ).fetchone()[0])

    def finish_fix(self, incident_id: int, status: str, fix: dict | None) -> None:
        self._run(lambda db: db.execute(
            "UPDATE incidents SET status = ?, fix = COALESCE(?, fix) WHERE id = ?",
            (status, json.dumps(fix) if fix else None, incident_id),
        ))

    def finish(self, incident_id: int, status: str, spent_usd: float, report: dict | None) -> None:
        self.add_cost(incident_id, spent_usd)
        self._run(
            lambda db: db.execute(
                "UPDATE incidents SET status = ?, report = COALESCE(?, report) WHERE id = ?",
                (status, json.dumps(report) if report else None, incident_id),
            )
        )

    def set_status(self, incident_id: int, status: str) -> None:
        self._run(lambda db: db.execute(
            "UPDATE incidents SET status = ? WHERE id = ?", (status, incident_id)
        ))

    def set_decision(self, incident_id: int, decision: str) -> None:
        self._run(lambda db: db.execute(
            "UPDATE incidents SET decision = ? WHERE id = ?", (decision, incident_id)
        ))

    def set_deployed(self, incident_id: int) -> None:
        self._run(lambda db: db.execute(
            "UPDATE incidents SET status = 'deployed', deployed_at = ? WHERE id = ?", (now(), incident_id)
        ))

    def link_pull(self, incident_id: int, pull: dict) -> None:
        """Save the pull request and the exact commit it was opened with."""
        self._run(lambda db: db.execute(
            """UPDATE incidents SET status = 'pr_open', pr_url = ?, pr_number = ?, pr_commit = ?,
                                    decision = NULL WHERE id = ?""",
            (pull["html_url"], pull["number"], pull["head"]["sha"], incident_id),
        ))

    def get(self, incident_id: int) -> sqlite3.Row | None:
        return next((row for row in self.all() if row["id"] == incident_id), None)

    def with_status(self, status: str) -> list[int]:
        rows = self._run(
            lambda db: db.execute(
                "SELECT id FROM incidents WHERE status = ? ORDER BY id", (status,)
            ).fetchall()
        )
        return [row["id"] for row in rows]

    def release_unfinished(self, only_mine: bool = False) -> list[int]:
        """Mark work that was left unfinished. It isn't retried, because it may have cost money."""
        found = [
            row for row in self.all()
            if row["status"] in IN_PROGRESS and (not only_mine or row["id"] in self.claimed)
        ]
        for row in found:  # An unopened pull request still has its fix, so only that step is repeated.
            self.set_status(row["id"], "fix_ready" if row["status"] == "opening_pr" else "failed")
        return [row["id"] for row in found if row["status"] != "opening_pr"]

    def close(self, incident_id: int) -> bool:
        """After this, the same problem opens a new incident. Work in progress can't be closed."""
        marks = ", ".join("?" * len(IN_PROGRESS))
        return self._run(
            lambda db: db.execute(
                f"""UPDATE incidents SET status = 'closed', closed_at = ?
                    WHERE id = ? AND status NOT IN ('closed', {marks})""",
                (now(), incident_id, *IN_PROGRESS),
            ).rowcount
        ) == 1

    def all(self) -> list[sqlite3.Row]:
        return self._run(lambda db: db.execute("SELECT * FROM incidents ORDER BY id").fetchall())
