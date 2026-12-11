"""Personal access tokens: let Claude (or another tool) read SEO Connect as one signed-in person.

A token acts as the account that created it: the same projects and permissions, read-only, and it stops
working when the account is disabled or deleted, or when the token is revoked. Only a SHA-256 hash is stored;
the token itself is shown once, when it is created.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PREFIX = "sc_"
MAX_PER_USER = 10
TOUCH_EVERY = 300  # seconds between "last used" writes, so every request doesn't rewrite the store


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def public(record: dict[str, Any]) -> dict[str, Any]:
    """What the account page shows: never the hash."""
    return {"id": record["id"], "name": record["name"], "created_at": record["created_at"],
            "last_used_at": record.get("last_used_at"), "hint": record.get("hint")}


class TokenError(ValueError):
    """User-facing problem (too many tokens, empty name)."""


class ApiTokenStore:
    """PostgreSQL table `api_tokens` (row id = token hash), or one JSON file (memory only when neither)."""

    def __init__(self, table: Any = None, path: Path | None = None) -> None:
        self.table = table
        self.path = None if table is not None else path
        self._lock = threading.Lock()
        self._mem: dict[str, dict[str, Any]] = {}  # hash -> record
        if self.path and self.path.is_file():
            try:
                self._mem = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._mem = {}

    # ---------------------------------------------------------------- storage

    def _all(self) -> dict[str, dict[str, Any]]:
        if self.table is None:
            return self._mem
        return {h: self.table.get(h) for h, _ in self.table.list_meta(5000)}

    def _put(self, digest: str, record: dict[str, Any]) -> None:
        if self.table is not None:
            self.table.put(digest, record, {"user_id": record["user_id"], "id": record["id"]})
            return
        self._mem[digest] = record
        self._write()

    def _drop(self, digest: str) -> None:
        if self.table is not None:
            self.table.delete(digest)
            return
        self._mem.pop(digest, None)
        self._write()

    def _write(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._mem, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)

    # ---------------------------------------------------------------- API

    def create(self, user_id: str, name: str) -> tuple[dict[str, Any], str]:
        name = " ".join((name or "").split())[:60]
        if not name:
            raise TokenError("Give the token a name, e.g. “Claude Desktop”.")
        with self._lock:
            if len(self.list(user_id)) >= MAX_PER_USER:
                raise TokenError(f"You can have up to {MAX_PER_USER} tokens. Revoke one you no longer use.")
            token = PREFIX + secrets.token_urlsafe(32)
            record = {"id": secrets.token_hex(6), "user_id": user_id, "name": name, "hint": token[-4:],
                      "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "last_used_at": None}
            self._put(_hash(token), record)
        return record, token

    def list(self, user_id: str) -> list[dict[str, Any]]:
        mine = [r for r in self._all().values() if r and r.get("user_id") == user_id]
        return sorted(mine, key=lambda r: r["created_at"], reverse=True)

    def revoke(self, user_id: str, token_id: str) -> bool:
        with self._lock:
            for digest, r in self._all().items():
                if r and r.get("user_id") == user_id and r.get("id") == token_id:
                    self._drop(digest)
                    return True
        return False

    def revoke_all(self, user_id: str) -> None:
        with self._lock:
            for digest, r in list(self._all().items()):
                if r and r.get("user_id") == user_id:
                    self._drop(digest)

    def user_for(self, token: str | None) -> str | None:
        """The account id a presented token belongs to, or None."""
        if not token or not token.startswith(PREFIX) or len(token) > 100:
            return None
        digest = _hash(token)
        record = self.table.get(digest) if self.table is not None else self._mem.get(digest)
        if not record:
            return None
        now = time.time()
        last = record.get("_touched", 0)
        if now - last > TOUCH_EVERY:
            record = {**record, "_touched": now,
                      "last_used_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            with self._lock:
                self._put(digest, record)
        return record["user_id"]
