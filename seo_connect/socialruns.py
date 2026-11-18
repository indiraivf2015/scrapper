"""Social listening runs saved per project (insights only), so other pages can use them later: the Blog planner
lists them like Keyword research searches. Raw posts are not kept here; only what planning needs."""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

KEEP = 30  # newest runs kept per project


def compact(result: dict[str, Any], *, project_id: str, location: str | None, by: str | None) -> dict[str, Any]:
    """The part of one Social listening result worth keeping: questions, worries, topics, sentiment."""
    ins = result.get("insights") or {}
    text = lambda s, n: " ".join(str(s or "").split())[:n]  # noqa: E731
    overall = (ins.get("sentiment") or {}).get("overall") or {}
    return {
        "id": uuid.uuid4().hex[:12], "project_id": project_id, "query": text(result.get("query"), 200),
        "location": location or "", "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "by": by,
        "total_results": result.get("total_results", 0),
        "platforms": sorted(k for k, v in (result.get("platforms") or {}).items() if v.get("status") == "ok"),
        "open_queries": [text(q.get("question"), 300) for q in ins.get("open_queries") or [] if q.get("question")][:60],
        "pain_points": [text(p.get("content_snippet") or p.get("title"), 300) for p in ins.get("pain_points") or []
                        if p.get("content_snippet") or p.get("title")][:20],
        "trending_topics": [text(t.get("term"), 60) for t in ins.get("trending_topics") or [] if t.get("term")][:20],
        "sentiment": {k: overall.get(k) for k in ("average", "positive", "neutral", "negative")},
    }


def summary(run: dict[str, Any]) -> dict[str, Any]:
    return {k: run.get(k) for k in ("id", "project_id", "query", "location", "created_at", "by", "total_results",
                                    "platforms")} | {"questions": len(run.get("open_queries") or []),
                                                     "pain_points": len(run.get("pain_points") or [])}


class SocialRunStore:
    """PostgreSQL table `social_runs`, or JSON files under data/social_runs (memory only when neither)."""

    def __init__(self, table: Any = None, folder: Path | None = None) -> None:
        self.table = table
        self.folder = None if table is not None else folder
        self._mem: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        if self.folder and self.folder.is_dir():
            for f in self.folder.glob("*.json"):
                try:
                    self._mem[f.stem] = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue

    def save(self, run: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.table is not None:
                self.table.put(run["id"], run, summary(run))
            else:
                self._mem[run["id"]] = run
                if self.folder:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    (self.folder / f"{run['id']}.json").write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
        self._trim(run["project_id"])
        return run

    def get(self, run_id: str) -> dict[str, Any] | None:
        if not re.fullmatch(r"[0-9a-f]{12}", run_id or ""):
            return None
        return self.table.get(run_id) if self.table is not None else self._mem.get(run_id)

    def list(self, project_id: str, default_project: str | None = None) -> list[dict[str, Any]]:
        mine = lambda pid: (pid or default_project) == project_id  # noqa: E731
        if self.table is not None:
            rows = [m for _, m in self.table.list_meta(500) if m and mine(m.get("project_id"))]
        else:
            rows = [summary(r) for r in self._mem.values() if mine(r.get("project_id"))]
        return sorted(rows, key=lambda r: r.get("created_at") or "", reverse=True)

    def _trim(self, project_id: str) -> None:
        for old in self.list(project_id)[KEEP:]:
            if self.table is not None:
                self.table.delete(old["id"])
            else:
                self._mem.pop(old["id"], None)
                if self.folder:
                    (self.folder / f"{old['id']}.json").unlink(missing_ok=True)
