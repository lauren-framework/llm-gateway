"""Optional SQLite persistence for operational data.

When ``database.enabled`` is true the gateway persists two things:

* **virtual keys** — hashed key material with model restrictions, admin
  permission, expiry and revocation, in addition to (or instead of) YAML
  declared keys, and
* **request records** — per-request operational metadata (model, provider,
  status, latency, token counts, request id). Prompts, completions and
  credentials are never persisted.

Writes run on a worker thread so the event loop is never blocked.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llm_gateway.core.configuration import ConfigurationManager
from llm_gateway.exceptions import ConfigurationError

__all__ = ["OperationalStore", "RequestRecord", "StoredKey", "hash_key"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS virtual_keys (
    key_hash     TEXT PRIMARY KEY,
    key_name     TEXT NOT NULL,
    models_allowed TEXT NOT NULL DEFAULT '[]',
    admin        INTEGER NOT NULL DEFAULT 0,
    expires_at   TEXT,
    disabled     INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS request_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           REAL NOT NULL,
    request_id   TEXT,
    model        TEXT,
    provider     TEXT,
    status       INTEGER,
    latency_ms   REAL,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    stream       INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_request_log_ts ON request_log(ts);
"""


def hash_key(token: str) -> str:
    """SHA-256 hash of an API key token (key material is never stored raw)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class StoredKey:
    """A virtual key loaded from the store."""

    name: str
    admin: bool
    allowed_models: frozenset[str] | None
    expires_at: str | None
    disabled: bool


@dataclass(frozen=True)
class RequestRecord:
    """Operational metadata of one completed request."""

    request_id: str | None
    model: str | None
    provider: str | None
    status: int | None
    latency_ms: float | None
    input_tokens: int = 0
    output_tokens: int = 0
    stream: bool = False


class OperationalStore:
    """Small synchronous SQLite store, driven from the event loop via threads.

    When ``enabled`` is ``False`` the instance is inert: every method is a
    safe no-op, so callers never need feature checks.
    """

    def __init__(self, config_manager: ConfigurationManager, *, enabled: bool | None = None) -> None:
        database = config_manager.config.database
        self._retention = 10000
        if enabled is None:
            enabled = database.enabled
        self._enabled = enabled
        self._tasks: set[asyncio.Task[None]] = set()
        if not self._enabled:
            self._conn = None
            self._path = ""
            return
        self._path = _sqlite_path(database.url)
        ensure_parent(self._path)
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.executescript(_SCHEMA)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.commit()

    @property
    def enabled(self) -> bool:
        """Whether persistence is active."""
        return self._enabled

    @property
    def path(self) -> str:
        """Filesystem path of the SQLite database (empty when disabled)."""
        return self._path

    # --- virtual keys -----------------------------------------------------------

    def upsert_key(
        self,
        token: str,
        *,
        name: str,
        models_allowed: list[str] | None = None,
        admin: bool = False,
        expires_at: str | None = None,
        disabled: bool = False,
    ) -> None:
        """Insert or update a virtual key (only the token hash is stored)."""
        if not self._enabled:
            return
        self._conn.execute(
            "INSERT INTO virtual_keys (key_hash, key_name, models_allowed, admin, expires_at, disabled, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(key_hash) DO UPDATE SET key_name=excluded.key_name,"
            " models_allowed=excluded.models_allowed, admin=excluded.admin,"
            " expires_at=excluded.expires_at, disabled=excluded.disabled",
            (
                hash_key(token),
                name,
                json.dumps(models_allowed or []),
                int(admin),
                expires_at,
                int(disabled),
                time.time(),
            ),
        )
        self._conn.commit()

    def find_key(self, token: str) -> StoredKey | None:
        """Look up a key by token; ``None`` when unknown or disabled."""
        if not self._enabled:
            return None
        row = self._conn.execute(
            "SELECT key_name, models_allowed, admin, expires_at, disabled"
            " FROM virtual_keys WHERE key_hash = ?",
            (hash_key(token),),
        ).fetchone()
        if row is None:
            return None
        name, models_raw, admin, expires_at, disabled = row
        models = json.loads(models_raw) if models_raw else []
        return StoredKey(
            name=str(name),
            admin=bool(admin),
            allowed_models=frozenset(models) if models else None,
            expires_at=str(expires_at) if expires_at else None,
            disabled=bool(disabled),
        )

    def list_keys(self) -> list[dict[str, Any]]:
        """All stored keys with metadata (no key material)."""
        if not self._enabled:
            return []
        rows = self._conn.execute(
            "SELECT key_name, models_allowed, admin, expires_at, disabled, created_at FROM virtual_keys"
        ).fetchall()
        return [
            {
                "key_name": row[0],
                "models_allowed": json.loads(row[1]),
                "admin": bool(row[2]),
                "expires_at": row[3],
                "disabled": bool(row[4]),
                "created_at": row[5],
            }
            for row in rows
        ]

    # --- request log ------------------------------------------------------------

    def log_request(self, record: RequestRecord) -> None:
        """Insert one request record and prune old rows."""
        if not self._enabled:
            return
        self._conn.execute(
            "INSERT INTO request_log (ts, request_id, model, provider, status, latency_ms,"
            " input_tokens, output_tokens, stream) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                time.time(),
                record.request_id,
                record.model,
                record.provider,
                record.status,
                record.latency_ms,
                record.input_tokens,
                record.output_tokens,
                int(record.stream),
            ),
        )
        self._conn.execute(
            "DELETE FROM request_log WHERE id NOT IN"
            " (SELECT id FROM request_log ORDER BY ts DESC LIMIT ?)",
            (self._retention,),
        )
        self._conn.commit()

    def recent_requests(self, limit: int = 100) -> list[dict[str, Any]]:
        """The most recent request records (operational metadata only)."""
        if not self._enabled:
            return []
        rows = self._conn.execute(
            "SELECT ts, request_id, model, provider, status, latency_ms, input_tokens,"
            " output_tokens, stream FROM request_log ORDER BY ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "ts": row[0],
                "request_id": row[1],
                "model": row[2],
                "provider": row[3],
                "status": row[4],
                "latency_ms": row[5],
                "input_tokens": row[6],
                "output_tokens": row[7],
                "stream": bool(row[8]),
            }
            for row in rows
        ]

    # --- async helpers -----------------------------------------------------------

    def log_request_async(self, record: RequestRecord) -> None:
        """Schedule ``log_request`` on a worker thread (fire and forget)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.log_request(record)
            return
        task = loop.create_task(asyncio.to_thread(self.log_request, record))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def close(self) -> None:
        """Close the database connection."""
        if self._conn is not None:
            self._conn.close()


def _sqlite_path(url: str) -> str:
    """Translate a ``sqlite:///...`` URL into a filesystem path."""
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///") :]
    if url.startswith("sqlite://"):
        return url[len("sqlite://") :]
    if url.startswith("sqlite:"):
        raise ConfigurationError(f"unsupported sqlite url '{url}'")
    return url


def ensure_parent(path: str) -> None:
    """Create the parent directory of ``path`` when missing."""
    parent = Path(path).parent
    if str(parent) not in ("", "."):
        parent.mkdir(parents=True, exist_ok=True)
