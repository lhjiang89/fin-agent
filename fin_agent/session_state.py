"""SQLite persistence for per-user, per-thread research session state."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class SessionState:
    user_id: str
    thread_id: str
    symbol: Optional[str]
    cutoff: Optional[str]
    latest_evidence_ids: list[str]
    last_question: Optional[str]
    updated_at: str


class SQLiteSessionStore:
    """Store thread-scoped state; user_id is part of the primary key."""

    def __init__(self, path: str | Path = ".state/fin_agent.sqlite3"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(str(self.path), timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self):
        with self._connect() as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS session_state (
                    user_id TEXT NOT NULL,
                    thread_id TEXT NOT NULL,
                    symbol TEXT,
                    cutoff TEXT,
                    latest_evidence_ids TEXT NOT NULL DEFAULT '[]',
                    last_question TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, thread_id)
                )"""
            )

    def get(self, user_id: str, thread_id: str) -> Optional[SessionState]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM session_state WHERE user_id=? AND thread_id=?",
                (user_id, thread_id),
            ).fetchone()
        if row is None:
            return None
        return SessionState(
            user_id=row["user_id"],
            thread_id=row["thread_id"],
            symbol=row["symbol"],
            cutoff=row["cutoff"],
            latest_evidence_ids=json.loads(row["latest_evidence_ids"]),
            last_question=row["last_question"],
            updated_at=row["updated_at"],
        )

    def save(self, state: SessionState) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO session_state
                    (user_id, thread_id, symbol, cutoff, latest_evidence_ids, last_question, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, thread_id) DO UPDATE SET
                        symbol=excluded.symbol,
                        cutoff=excluded.cutoff,
                        latest_evidence_ids=excluded.latest_evidence_ids,
                        last_question=excluded.last_question,
                        updated_at=excluded.updated_at""",
                (
                    state.user_id,
                    state.thread_id,
                    state.symbol,
                    state.cutoff,
                    json.dumps(state.latest_evidence_ids, ensure_ascii=False),
                    state.last_question,
                    state.updated_at,
                ),
            )


def make_session_state(
    user_id: str,
    thread_id: str,
    symbol: Optional[str],
    cutoff: Optional[str],
    latest_evidence_ids: list[str],
    last_question: Optional[str],
) -> SessionState:
    return SessionState(
        user_id=user_id,
        thread_id=thread_id,
        symbol=symbol,
        cutoff=cutoff,
        latest_evidence_ids=latest_evidence_ids,
        last_question=last_question,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )


def state_as_dict(state: SessionState) -> dict:
    return asdict(state)
