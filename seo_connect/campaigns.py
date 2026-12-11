"""Campaign plans saved per project, so the team (and Claude, through the MCP server) can open past ones.

The whole planner result is kept: the calendar with a brief per slot, Google Ads groups, the checks and the
regional research it was built from.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def prepare(result: dict[str, Any], *, project_id: str, by: str | None) -> dict[str, Any]:
    """The planner result with an id, its project, when it was made and by whom."""
    return {**result, "id": uuid.uuid4().hex[:12], "project_id": project_id, "by": by,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def summary(plan: dict[str, Any]) -> dict[str, Any]:
    items = (plan.get("plan") or {}).get("items") or []
    return {"id": plan.get("id"), "project_id": plan.get("project_id"), "created_at": plan.get("created_at"),
            "by": plan.get("by"), "month": plan.get("month"), "channel": plan.get("channel"),
            "channel_label": plan.get("channel_label"), "territory": (plan.get("territory") or {}).get("label"),
            "slots": len(items), "ad_groups": len((plan.get("plan") or {}).get("ad_groups") or []),
            "funnel": {f: sum(1 for i in items if i.get("funnel") == f) for f in ("TOFU", "MOFU", "BOFU")}}


class CampaignStore:
    """PostgreSQL table `campaigns`, or JSON files under data/campaigns (memory only when neither)."""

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

    def save(self, plan: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.table is not None:
                self.table.put(plan["id"], plan, summary(plan))
            else:
                self._mem[plan["id"]] = plan
                if self.folder:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    (self.folder / f"{plan['id']}.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        return plan

    def get(self, plan_id: str) -> dict[str, Any] | None:
        if not re.fullmatch(r"[0-9a-f]{12}", plan_id or ""):
            return None
        return self.table.get(plan_id) if self.table is not None else self._mem.get(plan_id)

    def list(self, project_id: str, default_project: str | None = None) -> list[dict[str, Any]]:
        mine = lambda pid: (pid or default_project) == project_id  # noqa: E731
        if self.table is not None:
            rows = [m for _, m in self.table.list_meta(1000) if m and mine(m.get("project_id"))]
        else:
            rows = [summary(p) for p in self._mem.values() if mine(p.get("project_id"))]
        return sorted(rows, key=lambda r: r.get("created_at") or "", reverse=True)

    def delete(self, plan_id: str) -> bool:
        with self._lock:
            if self.table is not None:
                return self.table.delete(plan_id)
            found = self._mem.pop(plan_id, None) is not None
            if found and self.folder:
                (self.folder / f"{plan_id}.json").unlink(missing_ok=True)
            return found
