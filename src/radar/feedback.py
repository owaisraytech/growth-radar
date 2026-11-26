"""Useful / Not useful votes on alerts. Kept in the app-state file so they survive refreshes;
keyed by the alert's stable key (detector + segment), not its rank."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path


class FeedbackStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS feedback "
                "(alert_key TEXT, alert_id TEXT, "
                "vote TEXT CHECK (vote IN ('useful', 'not_useful')), at TEXT)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def vote(self, alert_key: str, alert_id: str, vote: str) -> None:
        with self._connect() as con:
            con.execute(
                "INSERT INTO feedback VALUES (?, ?, ?, ?)",
                (alert_key, alert_id, vote, datetime.now(UTC).isoformat(timespec="seconds")),
            )

    def counts(self) -> dict[str, tuple[int, int]]:
        """alert_key -> (useful, not useful)."""
        with self._connect() as con:
            rows = con.execute(
                "SELECT alert_key, sum(vote = 'useful'), sum(vote = 'not_useful') "
                "FROM feedback GROUP BY alert_key"
            ).fetchall()
        return {k: (int(u), int(n)) for k, u, n in rows}
