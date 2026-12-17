"""Bring the production PostgreSQL database up to date before starting a new SEO Connect release.

    python scripts/migrate.py --status     # what is applied, what is pending (changes nothing)
    python scripts/migrate.py --dry-run    # print the SQL that would run (changes nothing)
    python scripts/migrate.py              # apply pending migrations, seed permissions, copy calendar files

Reads DB_HOST ... DB_DATABASE from .env, the same as the server. What it does, in order:

1. Runs every migrations/NNNN_*.sql not yet recorded in the `schema_migrations` table, each in its own
   transaction (all of a file or none of it), and records it with a checksum.
2. Creates and seeds the permission tables (pages, actions, built-in roles) through seo_connect/rbac.py.
   Existing roles and grants are kept; only missing pages and actions are added.
3. Copies saved calendars from data/calendars/*.json (made while the app ran without a database) into the
   `calendars` table. A calendar already in the table is never overwritten.

Safe to run more than once. It never drops or deletes anything.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from seo_connect.calendars import summary as calendar_summary  # noqa: E402
from seo_connect.config import Settings  # noqa: E402
from seo_connect.db import TABLES, Database  # noqa: E402
from seo_connect.rbac import RbacStore  # noqa: E402

MIGRATIONS = ROOT / "migrations"
DATA = ROOT / "data"


def migration_files() -> list[Path]:
    return sorted(p for p in MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def applied(db: Database) -> dict[str, str]:
    db.run("""create table if not exists schema_migrations (
                version text primary key, checksum text not null, applied_at timestamptz not null default now())""")
    return dict(db.run("select version, checksum from schema_migrations", fetch=True))


def existing_tables(db: Database) -> set[str]:
    rows = db.run("select table_name from information_schema.tables where table_schema = current_schema()", fetch=True)
    return {r[0] for r in rows}


def copy_calendar_files(db: Database) -> tuple[int, int]:
    folder = DATA / "calendars"
    copied = skipped = 0
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            cal = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            print(f"  ! {f.name}: not valid JSON, skipped")
            continue
        cal_id = cal.get("id") or f.stem
        if db.run("select 1 from calendars where id = %s", (cal_id,), fetch=True):
            skipped += 1
            continue
        db.table("calendars").put(cal_id, {**cal, "id": cal_id}, calendar_summary(cal))
        if cal.get("created_at"):
            db.run("update calendars set created_at = %s::timestamptz where id = %s", (cal["created_at"], cal_id))
        copied += 1
    return copied, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="show applied and pending migrations, change nothing")
    mode.add_argument("--dry-run", action="store_true", help="print the SQL that would run, change nothing")
    parser.add_argument("--skip-files", action="store_true", help="don't copy data/calendars/*.json into the database")
    args = parser.parse_args()

    settings = Settings.from_env(ROOT / ".env")
    db = Database.from_settings(settings)
    if db is None:
        print("DB_HOST is not set in .env: the app is using JSON files under data/, so there is nothing to migrate.",
              file=sys.stderr)
        return 1
    print(f"Database {settings.db_name} at {settings.db_host}:{settings.db_port} (schema {db.schema})")
    try:
        db.ping()
    except Exception as exc:  # noqa: BLE001
        print(f"Can't connect: {exc}", file=sys.stderr)
        return 1

    done = applied(db)
    files = migration_files()
    pending = [f for f in files if f.stem not in done]
    for f in files:
        if f.stem in done and done[f.stem] != checksum(f):
            print(f"  ! {f.name} was changed after it was applied. Add a new migration instead of editing it.")

    if args.status or args.dry_run:
        for f in files:
            print(f"  {'applied' if f.stem in done else 'PENDING'}  {f.name}")
        missing = [t for t in TABLES if t not in existing_tables(db)]
        print(f"Tables the app needs that don't exist yet: {', '.join(missing) or 'none'}")
        if args.dry_run:
            for f in pending:
                print(f"\n-- {f.name}\n{f.read_text(encoding='utf-8')}")
        return 0

    db.run(f'create schema if not exists "{db.schema}"')
    for f in pending:
        print(f"  applying {f.name} ...", end=" ", flush=True)
        db.transaction([(f.read_text(encoding="utf-8"), None),
                        ("insert into schema_migrations (version, checksum) values (%s, %s)", (f.stem, checksum(f)))])
        print("ok")
    if not pending:
        print("  no pending migrations")

    missing = [t for t in TABLES if t not in existing_tables(db)]
    if missing:
        print(f"Still missing after the migrations: {', '.join(missing)}. Add a migration for them.", file=sys.stderr)
        return 1

    rbac = RbacStore(db)  # creates the six permission tables if needed and adds missing pages and actions
    print(f"  permissions: {len(rbac.pages)} pages, {len(rbac.page_actions)} page actions, {len(rbac.roles)} roles")

    if not args.skip_files:
        copied, skipped = copy_calendar_files(db)
        print(f"  calendars from data/calendars: {copied} copied, {skipped} already in the database")

    db.close()
    print("Done. Start (or restart) the server now.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
