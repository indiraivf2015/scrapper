"""Copy everything in data/ (JSON files) into the PostgreSQL database set in .env (DB_HOST ... DB_DATABASE).

    python scripts/migrate_to_db.py

Safe to run more than once: rows are upserted by id, nothing is deleted, and the files stay as a backup.
Caches (Trends, regional research) keep their original age so they still expire on time.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from seo_connect.config import Settings  # noqa: E402
from seo_connect.db import connect  # noqa: E402

DATA = ROOT / "data"


def read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def main() -> int:
    settings = Settings.from_env(ROOT / ".env")
    db = connect(settings)
    if db is None:
        print("DB_HOST is not set in .env: nothing to migrate to.", file=sys.stderr)
        return 1
    print(f"Migrating data/ into {settings.db_name} at {settings.db_host}:{settings.db_port}")
    counts: dict[str, int] = {}

    users = read(DATA / "users.json") or []
    t = db.table("users"); existing = t.load()
    t.sync({**existing, **{u["id"]: u for u in users}}); counts["users"] = len(users)

    for name in ("manual_answers", "ai_answers"):
        data = read(DATA / f"{name}.json") or {}
        t = db.table(name); existing = t.load()
        t.sync({**existing, **data}); counts[name] = len(data)

    replies = read(DATA / "replies.json") or []
    t = db.table("replies"); existing = t.load()
    t.sync({**existing, **{r["id"]: r for r in replies if "id" in r}}); counts["replies"] = len(replies)

    youtube = read(DATA / "youtube_account.json")
    if youtube:
        db.table("settings").put("youtube_account", youtube)
    counts["youtube_account"] = int(bool(youtube))

    index = read(DATA / "searches" / "index.json") or []
    t = db.table("searches"); n = 0
    for summary in reversed(index):  # oldest first, so created_at keeps the original order
        doc = read(DATA / "searches" / f"{summary['id']}.json")
        if doc:
            t.put(summary["id"], doc, summary)
            db.run("update searches set created_at = %s::timestamptz where id = %s", (summary["created_at"], summary["id"]))
            n += 1
    counts["searches"] = n

    t = db.table("audits"); n = 0
    for f in sorted((DATA / "audits").glob("*.json")):
        a = read(f)
        if not a:
            continue
        summary = {"id": f.stem, "site": a["site"], "audited_at": a["audited_at"], "pages_crawled": a["pages_crawled"],
                   "scores": {k: v["score"] for k, v in a["scores"].items()}, "by": a.get("by")}
        t.put(f.stem, {**a, "id": f.stem}, summary)
        db.run("update audits set created_at = to_timestamp(%s) where id = %s", (a["audited_at"], f.stem))
        n += 1
    counts["audits"] = n

    t = db.table("cache"); n = 0
    for prefix, folder in (("trends", "trends"), ("regional", "regional")):
        for f in sorted((DATA / folder).glob("*.json")):
            doc = read(f)
            if doc:
                t.put(f"{prefix}:{f.stem}", doc)
                db.run("update cache set created_at = to_timestamp(%s), updated_at = to_timestamp(%s) where id = %s",
                       (f.stat().st_mtime, f.stat().st_mtime, f"{prefix}:{f.stem}"))
                n += 1
    counts["cache"] = n

    for name, n in counts.items():
        print(f"  {name:16} {n}")
    print("Done. The JSON files in data/ were left in place as a backup.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
