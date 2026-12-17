"""PostgreSQL storage for SEO Connect.

Every kind of data is one table with the same shape: id, data (JSONB), meta (JSONB summary for list views),
created_at and updated_at. The stores keep working the way they always have (load everything once, change it
in memory), and Table.sync() writes only the rows that actually changed.

Without DB_HOST in .env nothing here is used and the app keeps its JSON files under data/.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Iterable

import psycopg
from psycopg.types.json import Jsonb

from .config import Settings

log = logging.getLogger(__name__)

# roles live in the relational RBAC tables (seo_connect/rbac.py), not here
TABLES = ("users", "projects", "searches", "replies", "manual_answers", "ai_answers", "audits",
          "settings", "cache", "blog_plans", "social_runs", "campaigns", "api_tokens", "calendars")


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)


class Database:
    """One connection, shared by the app's tables behind a lock (the app is a single process)."""

    supports_sql = True  # the relational RBAC tables need real SQL (test doubles of this class don't have it)

    def __init__(self, *, host: str, port: int, user: str, password: str, dbname: str, ssl: bool = True,
                 schema: str = "public") -> None:
        self._params = {"host": host, "port": port, "user": user, "password": password, "dbname": dbname,
                        "sslmode": "require" if ssl else "prefer", "connect_timeout": 15,
                        "application_name": "seo-connect"}
        self.schema = schema
        self.dbname = dbname
        self._conn: psycopg.Connection | None = None
        self._lock = threading.RLock()

    @classmethod
    def from_settings(cls, settings: Settings) -> Database | None:
        if not settings.db_host:
            return None
        return cls(host=settings.db_host, port=settings.db_port, user=settings.db_user or "",
                   password=settings.db_password or "", dbname=settings.db_name, ssl=settings.db_ssl)

    def _connect(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(**self._params, autocommit=True)
            with self._conn.cursor() as cur:
                cur.execute(f'set search_path to "{self.schema}"')
        return self._conn

    def run(self, sql: str, params: Iterable[Any] | None = None, *, fetch: bool = False) -> list[tuple]:
        """Run one statement; reconnect once if the connection dropped (tunnel restart, idle timeout)."""
        with self._lock:
            for attempt in (1, 2):
                try:
                    with self._connect().cursor() as cur:
                        cur.execute(sql, params)
                        return cur.fetchall() if fetch else []
                except psycopg.OperationalError:
                    self.close()
                    if attempt == 2:
                        raise
        return []

    def transaction(self, statements: list[tuple[str, Iterable[Any]]]) -> None:
        with self._lock:
            conn = self._connect()
            with conn.transaction(), conn.cursor() as cur:
                for sql, params in statements:
                    cur.execute(sql, params)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def ensure_schema(self) -> None:
        self.run(f'create schema if not exists "{self.schema}"')
        for name in TABLES:
            self.run(f"""create table if not exists {name} (
                id text primary key,
                data jsonb not null,
                meta jsonb,
                created_at timestamptz not null default now(),
                updated_at timestamptz not null default now())""")
            self.run(f"create index if not exists {name}_updated_idx on {name} (updated_at desc)")
        self.run("create unique index if not exists users_email_key on users ((lower(data->>'email')))")

    def table(self, name: str) -> Table:
        if name not in TABLES:
            raise ValueError(f"unknown table {name}")
        return Table(self, name)

    def ping(self) -> str:
        return self.run("select current_database()", fetch=True)[0][0]


class Table:
    """One table. Remembers what it last read or wrote, so sync() only touches changed rows."""

    def __init__(self, db: Database, name: str) -> None:
        self.db, self.name = db, name
        self._known: dict[str, str] = {}

    # ------------------------------------------------ whole-collection stores (users, replies, answers…)
    def load(self) -> dict[str, Any]:
        rows = self.db.run(f"select id, data from {self.name}", fetch=True)
        self._known = {r[0]: _dump(r[1]) for r in rows}
        return {r[0]: r[1] for r in rows}

    def sync(self, items: dict[str, Any], meta: dict[str, Any] | None = None) -> None:
        """Make the table hold exactly `items`: upsert the changed ones, delete the missing ones."""
        dumped = {k: _dump(v) for k, v in items.items()}
        changed = [k for k, s in dumped.items() if self._known.get(k) != s]
        removed = [k for k in self._known if k not in dumped]
        if not changed and not removed:
            return
        statements = [(f"""insert into {self.name} (id, data, meta) values (%s, %s, %s)
                           on conflict (id) do update set data = excluded.data, meta = excluded.meta, updated_at = now()""",
                       (k, Jsonb(items[k]), Jsonb((meta or {}).get(k)) if (meta or {}).get(k) is not None else None))
                      for k in changed]
        if removed:
            statements.append((f"delete from {self.name} where id = any(%s)", (removed,)))
        self.db.transaction(statements)
        for k in changed:
            self._known[k] = dumped[k]
        for k in removed:
            self._known.pop(k, None)

    def version(self) -> tuple[int, Any]:
        """Cheap change detector: (row count, latest update)."""
        count, latest = self.db.run(f"select count(*), max(updated_at) from {self.name}", fetch=True)[0]
        return count, latest

    # ------------------------------------------------ item stores (searches, audits, cache)
    def get(self, item_id: str) -> Any | None:
        rows = self.db.run(f"select data from {self.name} where id = %s", (item_id,), fetch=True)
        return rows[0][0] if rows else None

    def get_fresh(self, item_id: str, max_age_seconds: float) -> Any | None:
        rows = self.db.run(f"select data from {self.name} where id = %s and updated_at > now() - make_interval(secs => %s)",
                           (item_id, max_age_seconds), fetch=True)
        return rows[0][0] if rows else None

    def put(self, item_id: str, data: Any, meta: Any = None) -> None:
        self.db.run(f"""insert into {self.name} (id, data, meta) values (%s, %s, %s)
                        on conflict (id) do update set data = excluded.data, meta = excluded.meta, updated_at = now()""",
                    (item_id, Jsonb(data), Jsonb(meta) if meta is not None else None))

    def delete(self, item_id: str) -> bool:
        return bool(self.db.run(f"delete from {self.name} where id = %s returning id", (item_id,), fetch=True))

    def delete_many(self, item_ids: list[str]) -> None:
        if item_ids:
            self.db.run(f"delete from {self.name} where id = any(%s)", (item_ids,))

    def list_meta(self, limit: int = 500) -> list[tuple[str, Any]]:
        """(id, meta) newest first: list pages never load full documents."""
        return [(r[0], r[1]) for r in self.db.run(
            f"select id, meta from {self.name} order by created_at desc limit %s", (limit,), fetch=True)]


def connect(settings: Settings) -> Database | None:
    """The app's database, schema ready; None when DB_HOST is not set. Fails loudly if it is set but unreachable."""
    db = Database.from_settings(settings)
    if db is None:
        return None
    started = time.perf_counter()
    db.ensure_schema()
    log.info("Connected to PostgreSQL database %s in %.1fs", db.ping(), time.perf_counter() - started)
    return db
