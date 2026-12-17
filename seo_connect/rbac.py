"""Roles and permissions, built the same way as the marketing agent (tables and tag format).

Tables (PostgreSQL when connected, otherwise kept in memory with the same shape):
  actions(id, action_code, name)                       VIEW, CREATE, UPDATE, DELETE, RUN, APPROVE, POST, ASSIGN_PERMISSION
  pages(id, page_code, name, icon, sequence, active)    MODULE_PAGE, e.g. USERS_ROLES; the module is the prefix
  page_actions(id, page_id, action_id, tag)             tag = PAGE_CODE + "_" + ACTION_CODE, e.g. USERS_ROLES_ASSIGN_PERMISSION
  roles(id, name, description, type, status, created_by, created_date, updated_by, updated_date)
  role_permissions(id, role_id, page_action_id, created_by, created_date)
  user_roles(user_id, role_id)
A user's permissions are the tags of all their active roles; a role of type SUPER_ADMIN has every permission.
Every API route needs one tag (ROUTES); a test checks that no /api route is left without a rule.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

ACTIONS: dict[str, str] = {"VIEW": "View", "CREATE": "Create", "UPDATE": "Update", "DELETE": "Delete", "RUN": "Run",
                           "APPROVE": "Approve", "POST": "Post", "ASSIGN_PERMISSION": "Assign Permissions"}
# (page_code, name, icon, sequence, actions)
PAGES: list[tuple[str, str, str, int, tuple[str, ...]]] = [
    ("RESEARCH_KEYWORDS", "Keyword research", "search", 10, ("VIEW", "RUN", "DELETE")),
    ("RESEARCH_SOCIAL", "Social listening", "bar-chart", 11, ("VIEW", "RUN")),
    ("RESEARCH_TRENDS", "Trends", "trending-up", 12, ("VIEW", "RUN")),
    ("CAMPAIGNS_PLANNER", "Campaign planner", "map-pin", 20, ("VIEW", "RUN")),
    ("CAMPAIGNS_CALENDAR", "Keyword calendar", "calendar", 21, ("VIEW", "RUN")),
    ("CAMPAIGNS_REPLIES", "Reply queue", "message-square", 22, ("VIEW", "CREATE", "UPDATE", "APPROVE", "POST", "DELETE")),
    ("CAMPAIGNS_BLOGS", "Blog planner", "file-text", 23, ("VIEW", "RUN", "DELETE")),
    ("OPTIMIZATION_AUDIT", "Site audit", "shield-check", 30, ("VIEW", "RUN", "DELETE")),
    ("OPTIMIZATION_SCHEMA", "Schema & llms.txt", "code", 31, ("VIEW",)),
    ("OPTIMIZATION_ANALYTICS", "Analytics", "bar-chart", 32, ("VIEW",)),
    ("USERS_USERS", "User Management", "users", 40, ("VIEW", "CREATE", "UPDATE", "DELETE")),
    ("USERS_ROLES", "Roles", "shield-check", 41, ("VIEW", "CREATE", "UPDATE", "DELETE", "ASSIGN_PERMISSION")),
    ("USERS_PROJECTS", "Projects", "layout-grid", 42, ("VIEW", "CREATE", "UPDATE", "DELETE")),
]
MODULES = {"RESEARCH": "Research", "CAMPAIGNS": "Campaigns", "OPTIMIZATION": "Optimization", "USERS": "User Management"}
ALL_TAGS: tuple[str, ...] = tuple(f"{code}_{a}" for code, _, _, _, actions in PAGES for a in actions)
TOOL_PAGES = ("RESEARCH_KEYWORDS", "RESEARCH_SOCIAL", "RESEARCH_TRENDS", "CAMPAIGNS_PLANNER", "CAMPAIGNS_CALENDAR",
              "CAMPAIGNS_REPLIES", "CAMPAIGNS_BLOGS", "OPTIMIZATION_AUDIT", "OPTIMIZATION_SCHEMA",
              "OPTIMIZATION_ANALYTICS")
ROLE_TYPES = ("SUPER_ADMIN", "ADMIN", "MARKETER", "REVIEWER", "VIEWER")
SUPER_ADMIN_TYPE = "SUPER_ADMIN"


def _tags(*patterns: str) -> list[str]:
    return [t for t in ALL_TAGS if any(re.fullmatch(p.replace("*", ".*"), t) for p in patterns)]


# Built-in roles (name, type, description, permissions). Super Admin's permissions are implied by its type.
BUILT_IN: list[tuple[str, str, str, list[str]]] = [
    ("Super Admin", "SUPER_ADMIN", "Full access to SEO Connect: every project, users and roles.", list(ALL_TAGS)),
    ("Admin", "ADMIN", "Runs every tool and manages projects and users; can't change roles.",
     _tags(*(f"{p}_*" for p in TOOL_PAGES), "USERS_PROJECTS_*", "USERS_USERS_VIEW", "USERS_USERS_CREATE",
           "USERS_USERS_UPDATE", "USERS_ROLES_VIEW")),
    ("Marketer", "MARKETER", "Researches, plans and drafts replies; can't approve or post.",
     _tags(*(f"{p}_VIEW" for p in TOOL_PAGES), *(f"{p}_RUN" for p in TOOL_PAGES),
           "CAMPAIGNS_REPLIES_CREATE", "CAMPAIGNS_REPLIES_UPDATE", "USERS_PROJECTS_VIEW")),
    ("Reviewer", "REVIEWER", "Read access to the tools; approves and posts replies.",
     _tags(*(f"{p}_VIEW" for p in TOOL_PAGES), "CAMPAIGNS_REPLIES_UPDATE", "CAMPAIGNS_REPLIES_APPROVE",
           "CAMPAIGNS_REPLIES_POST", "USERS_PROJECTS_VIEW")),
    ("Viewer", "VIEWER", "Read-only access to the tools.", _tags(*(f"{p}_VIEW" for p in TOOL_PAGES), "USERS_PROJECTS_VIEW")),
]
# role codes used before the relational tables (and by scripts): resolved to role ids by type
LEGACY_CODES = {"super_admin": "SUPER_ADMIN", "admin": "ADMIN", "marketer": "MARKETER", "reviewer": "REVIEWER",
                "viewer": "VIEWER", "member": "MARKETER"}


class RoleError(ValueError):
    """A role change the rules refuse (shown to the user as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


# ============================================================================================ store

class RbacStore:
    """The six RBAC tables. `db` = seo_connect.db.Database (PostgreSQL); None = the same tables in memory."""

    def __init__(self, db: Any = None, path: Path | None = None) -> None:
        """path: without PostgreSQL, the tables are saved to this JSON file so roles survive a restart."""
        self.db = db
        self.path = path if db is None else None
        self._lock = threading.RLock()
        # in-memory copies (the whole RBAC model is small: kept in memory, written through to SQL)
        self.actions: dict[int, dict] = {}
        self.pages: dict[int, dict] = {}
        self.page_actions: dict[int, dict] = {}
        self.roles: dict[int, dict] = {}
        self.role_permissions: dict[int, set[int]] = {}
        self.user_roles: dict[str, list[int]] = {}
        self._ids = {"actions": 0, "pages": 0, "page_actions": 0, "roles": 0}
        if db is not None:
            self._create_tables()
            self._load()
        elif self.path:
            self._load_file()
        self._seed()
        self._snapshot()

    # ------------------------------------------------ JSON file (no PostgreSQL)
    _TABLES = ("actions", "pages", "page_actions", "roles")

    def _load_file(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return
        for name in self._TABLES:
            setattr(self, name, {int(k): v for k, v in (data.get(name) or {}).items()})
        self.role_permissions = {int(k): set(v) for k, v in (data.get("role_permissions") or {}).items()}
        self.user_roles = {k: [int(r) for r in v] for k, v in (data.get("user_roles") or {}).items()}
        self._ids.update({k: int(v) for k, v in (data.get("ids") or {}).items() if k in self._ids})

    def _snapshot(self) -> None:
        """Write the in-memory tables to the JSON file (atomic). No-op with PostgreSQL or without a path."""
        if not self.path:
            return
        with self._lock:
            data = {**{name: getattr(self, name) for name in self._TABLES},
                    "role_permissions": {k: sorted(v) for k, v in self.role_permissions.items()},
                    "user_roles": self.user_roles, "ids": self._ids}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
            os.replace(tmp, self.path)

    # ------------------------------------------------ SQL
    def _create_tables(self) -> None:
        run = self.db.run
        # an older SEO Connect kept roles as JSON documents in a table also called "roles": keep it as a backup
        doc_style = run("select 1 from information_schema.columns where table_schema = current_schema() "
                        "and table_name = 'roles' and column_name = 'data'", fetch=True)
        if doc_style:
            run("alter table roles rename to roles_legacy_docs")
        run("""create table if not exists actions (
                 id serial primary key, action_code varchar(50) not null unique, name varchar(100) not null)""")
        run("""create table if not exists pages (
                 id serial primary key, page_code varchar(100) not null unique, name varchar(150) not null,
                 icon varchar(100), sequence integer, active boolean default true)""")
        run("""create table if not exists page_actions (
                 id serial primary key, page_id integer not null references pages(id) on delete cascade,
                 action_id integer not null references actions(id) on delete cascade, tag varchar(150) not null unique)""")
        run("""create table if not exists roles (
                 id serial primary key, name varchar(100) not null unique, description text, type varchar(30),
                 status boolean default true, created_by varchar(100), created_date timestamp default current_timestamp,
                 updated_by varchar(100), updated_date timestamp)""")
        run("""create table if not exists role_permissions (
                 id serial primary key, role_id integer not null references roles(id) on delete cascade,
                 page_action_id integer not null references page_actions(id) on delete cascade,
                 created_by varchar(100), created_date timestamp default current_timestamp,
                 unique (role_id, page_action_id))""")
        run("""create table if not exists user_roles (
                 user_id varchar(64) not null, role_id integer not null references roles(id) on delete cascade,
                 primary key (user_id, role_id))""")

    def _load(self) -> None:
        q = lambda sql: self.db.run(sql, fetch=True)  # noqa: E731
        self.actions = {r[0]: {"id": r[0], "action_code": r[1], "name": r[2]} for r in q("select id, action_code, name from actions")}
        self.pages = {r[0]: {"id": r[0], "page_code": r[1], "name": r[2], "icon": r[3], "sequence": r[4], "active": r[5]}
                      for r in q("select id, page_code, name, icon, sequence, active from pages")}
        self.page_actions = {r[0]: {"id": r[0], "page_id": r[1], "action_id": r[2], "tag": r[3]}
                             for r in q("select id, page_id, action_id, tag from page_actions")}
        self.roles = {r[0]: {"id": r[0], "name": r[1], "description": r[2], "type": r[3], "status": r[4],
                             "created_by": r[5], "created_date": _iso(r[6]), "updated_by": r[7], "updated_date": _iso(r[8])}
                      for r in q("select id, name, description, type, status, created_by, created_date, updated_by, "
                                 "updated_date from roles")}
        self.role_permissions = {}
        for role_id, pa_id in q("select role_id, page_action_id from role_permissions"):
            self.role_permissions.setdefault(role_id, set()).add(pa_id)
        self.user_roles = {}
        for user_id, role_id in q("select user_id, role_id from user_roles order by role_id"):
            self.user_roles.setdefault(user_id, []).append(role_id)

    def _next(self, table: str, existing: dict) -> int:
        self._ids[table] = max([self._ids[table], *existing.keys()]) + 1
        return self._ids[table]

    def _insert(self, table: str, row: dict) -> int:
        """Insert one row; returns its id (SQL serial, or the next number in memory)."""
        if self.db is None:
            return self._next(table, getattr(self, table))
        cols = list(row)
        sql = f"insert into {table} ({', '.join(cols)}) values ({', '.join(['%s'] * len(cols))}) returning id"
        return self.db.run(sql, [row[c] for c in cols], fetch=True)[0][0]

    # ------------------------------------------------ seed: actions, pages, page_actions, built-in roles
    def _seed(self) -> None:
        with self._lock:
            by_code = {a["action_code"]: a for a in self.actions.values()}
            for code, name in ACTIONS.items():
                if code not in by_code:
                    aid = self._insert("actions", {"action_code": code, "name": name})
                    self.actions[aid] = by_code[code] = {"id": aid, "action_code": code, "name": name}
            pages_by_code = {p["page_code"]: p for p in self.pages.values()}
            tags = {pa["tag"] for pa in self.page_actions.values()}
            fresh_tags: set[str] = set()  # pages added in an update: granted to the built-in roles below
            for code, name, icon, seq, actions in PAGES:
                page = pages_by_code.get(code)
                if not page:
                    pid = self._insert("pages", {"page_code": code, "name": name, "icon": icon, "sequence": seq, "active": True})
                    page = self.pages[pid] = {"id": pid, "page_code": code, "name": name, "icon": icon, "sequence": seq, "active": True}
                for action in actions:
                    tag = f"{code}_{action}"
                    if tag not in tags:
                        row = {"page_id": page["id"], "action_id": by_code[action]["id"], "tag": tag}
                        paid = self._insert("page_actions", row)
                        self.page_actions[paid] = {"id": paid, **row}
                        tags.add(tag)
                        fresh_tags.add(tag)
            names = {r["name"].lower() for r in self.roles.values()}
            for name, rtype, description, perms in BUILT_IN:
                if name.lower() in names:
                    role = next(r for r in self.roles.values() if r["name"].lower() == name.lower())
                    grant = {self._tag_id(t) for t in perms if t in fresh_tags}
                    if grant and role.get("created_by") == "system":  # existing built-in role gets the new page
                        self._write_permissions(role["id"], self.role_permissions.get(role["id"], set()) | grant, "system")
                    continue
                rid = self._insert("roles", {"name": name, "description": description, "type": rtype, "status": True,
                                             "created_by": "system"})
                self.roles[rid] = {"id": rid, "name": name, "description": description, "type": rtype, "status": True,
                                   "created_by": "system", "created_date": _iso(_now()), "updated_by": None, "updated_date": None}
                self._write_permissions(rid, {self._tag_id(t) for t in perms}, "system")

    # ------------------------------------------------ reads
    def _tag_id(self, tag: str) -> int:
        return next(pa["id"] for pa in self.page_actions.values() if pa["tag"] == tag)

    def tag_of(self, page_action_id: int) -> str | None:
        pa = self.page_actions.get(page_action_id)
        return pa["tag"] if pa else None

    def catalog(self) -> list[dict]:
        """Pages with their actions, in menu order (what the permissions screen lists)."""
        out = []
        for page in sorted(self.pages.values(), key=lambda p: (p["sequence"] or 0, p["id"])):
            if page.get("active") is False:
                continue
            pas = sorted((pa for pa in self.page_actions.values() if pa["page_id"] == page["id"]),
                         key=lambda pa: list(ACTIONS).index(self.actions[pa["action_id"]]["action_code"])
                         if self.actions[pa["action_id"]]["action_code"] in ACTIONS else 99)
            prefix = page["page_code"].split("_", 1)[0]
            out.append({**page, "module": prefix, "module_name": MODULES.get(prefix, prefix.title()),
                        "page_actions": [{"id": pa["id"], "tag": pa["tag"], "action": {
                            "id": pa["action_id"], **{k: self.actions[pa["action_id"]][k] for k in ("action_code", "name")}}}
                            for pa in pas]})
        return out

    def list_roles(self) -> list[dict]:
        order = {name: i for i, (name, *_rest) in enumerate(BUILT_IN)}
        return sorted((self.role_view(r) for r in self.roles.values()), key=lambda r: (order.get(r["name"], 99), r["name"].lower()))

    def role_view(self, role: dict) -> dict:
        rid = role["id"]
        return {**role, "builtin": role.get("created_by") == "system" and role["name"] in {b[0] for b in BUILT_IN},
                "locked": role.get("type") == SUPER_ADMIN_TYPE,
                "permission_ids": sorted(self.role_permissions.get(rid, set())),
                "permissions": [self.tag_of(i) for i in sorted(self.role_permissions.get(rid, set()))],
                "users": sum(1 for ids in self.user_roles.values() if rid in ids)}

    def get(self, role_id: int) -> dict:
        return self.roles[int(role_id)]  # KeyError -> 404

    def exists(self, role_id: Any) -> bool:
        try:
            return int(role_id) in self.roles
        except (TypeError, ValueError):
            return False

    def resolve(self, refs: list[Any]) -> list[int]:
        """Role ids from ids, names or old role codes ('super_admin', 'admin', 'member'...). Unknown -> RoleError."""
        out: list[int] = []
        for ref in refs:
            if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
                rid = int(ref)
            elif isinstance(ref, str) and ref.lower() in LEGACY_CODES:
                rid = next((r["id"] for r in self.roles.values() if r.get("type") == LEGACY_CODES[ref.lower()]), -1)
            else:
                rid = next((r["id"] for r in self.roles.values() if r["name"].lower() == str(ref).lower()), -1)
            if rid not in self.roles:
                raise RoleError(f"Unknown role: {ref}")
            if rid not in out:
                out.append(rid)
        return out

    @property
    def super_admin_ids(self) -> set[int]:
        return {r["id"] for r in self.roles.values() if r.get("type") == SUPER_ADMIN_TYPE}

    def is_super_admin(self, role_ids: list[int]) -> bool:
        return any(rid in self.super_admin_ids and self.roles[rid].get("status", True) for rid in role_ids)

    def permissions(self, role_ids: list[int]) -> set[str]:
        """Tags of the given active roles (Super Admin: all)."""
        if self.is_super_admin(role_ids):
            return set(ALL_TAGS)
        tags: set[str] = set()
        for rid in role_ids:
            role = self.roles.get(rid)
            if role and role.get("status", True):
                tags |= {self.tag_of(i) for i in self.role_permissions.get(rid, set())} - {None}
        return tags

    def user_role_ids(self, user_id: str) -> list[int]:
        return list(self.user_roles.get(user_id, []))

    def users_with_role(self, role_id: int) -> int:
        return sum(1 for ids in self.user_roles.values() if int(role_id) in ids)

    # ------------------------------------------------ writes
    def set_user_roles(self, user_id: str, role_ids: list[int]) -> None:
        """Same as the marketing agent's assign_user_roles(): replace the user's roles in one transaction."""
        role_ids = [int(r) for r in dict.fromkeys(role_ids)]
        with self._lock:
            if self.db is not None:
                statements = [("delete from user_roles where user_id = %s", (user_id,))]
                statements += [("insert into user_roles (user_id, role_id) values (%s, %s) on conflict do nothing", (user_id, r))
                               for r in role_ids]
                self.db.transaction(statements)
            self.user_roles[user_id] = role_ids

    def forget_user(self, user_id: str) -> None:
        self.set_user_roles(user_id, [])
        self.user_roles.pop(user_id, None)

    def _clean_name(self, name: str, role_id: int | None = None) -> str:
        name = " ".join((name or "").split())
        if not 2 <= len(name) <= 100:
            raise RoleError("Role name must be 2 to 100 characters.")
        if any(r["name"].lower() == name.lower() and r["id"] != role_id for r in self.roles.values()):
            raise RoleError("A role with this name already exists.")
        return name

    def create_role(self, *, name: str, description: str = "", rtype: str | None = None, status: bool = True,
                    by: str | None = None) -> dict:
        with self._lock:
            name = self._clean_name(name)
            if rtype is not None and rtype not in ROLE_TYPES:
                raise RoleError("Unknown role type.")
            row = {"name": name, "description": (description or "").strip()[:500] or None, "type": rtype,
                   "status": bool(status), "created_by": by}
            rid = self._insert("roles", row)
            self.roles[rid] = {"id": rid, **row, "created_date": _iso(_now()), "updated_by": None, "updated_date": None}
            return self.role_view(self.roles[rid])

    def update_role(self, role_id: int, *, name: str | None = None, description: str | None = None,
                    rtype: str | None = "__keep__", status: bool | None = None, by: str | None = None) -> dict:
        with self._lock:
            role = self.get(role_id)
            if role.get("type") == SUPER_ADMIN_TYPE and (status is False or (rtype not in ("__keep__", SUPER_ADMIN_TYPE))):
                if self._other_active_super_admin_roles(role["id"]) == 0:
                    raise RoleError("At least one active Super Admin role is required.")
            changes: dict[str, Any] = {}
            if name is not None:
                changes["name"] = self._clean_name(name, role["id"])
            if description is not None:
                changes["description"] = description.strip()[:500] or None
            if rtype != "__keep__":
                if rtype is not None and rtype not in ROLE_TYPES:
                    raise RoleError("Unknown role type.")
                changes["type"] = rtype
            if status is not None:
                changes["status"] = bool(status)
            if changes:
                changes.update(updated_by=by, updated_date=_now())
                if self.db is not None:
                    sets = ", ".join(f"{k} = %s" for k in changes)
                    self.db.run(f"update roles set {sets} where id = %s", [*changes.values(), role["id"]])
                role.update({k: _iso(v) for k, v in changes.items()})
            return self.role_view(role)

    def _other_active_super_admin_roles(self, role_id: int) -> int:
        return sum(1 for r in self.roles.values() if r["id"] != role_id and r.get("type") == SUPER_ADMIN_TYPE and r.get("status", True))

    def set_role_permissions(self, role_id: int, page_action_ids: list[int], by: str | None = None) -> dict:
        with self._lock:
            role = self.get(role_id)
            if role.get("type") == SUPER_ADMIN_TYPE:
                raise RoleError("Super Admin always has every permission and can't be changed.")
            ids = {int(i) for i in page_action_ids}
            unknown = ids - set(self.page_actions)
            if unknown:
                raise RoleError(f"Unknown permission id(s): {', '.join(str(i) for i in sorted(unknown)[:5])}")
            self._write_permissions(role["id"], ids, by)
            return self.role_view(role)

    def _write_permissions(self, role_id: int, ids: set[int], by: str | None) -> None:
        if self.db is not None:
            statements = [("delete from role_permissions where role_id = %s", (role_id,))]
            statements += [("insert into role_permissions (role_id, page_action_id, created_by) values (%s, %s, %s)",
                            (role_id, i, by)) for i in sorted(ids)]
            self.db.transaction(statements)
        self.role_permissions[role_id] = set(ids)

    def delete_role(self, role_id: int) -> None:
        with self._lock:
            role = self.get(role_id)
            if role.get("created_by") == "system" and role["name"] in {b[0] for b in BUILT_IN}:
                raise RoleError("Built-in roles can't be deleted (you can change their permissions or deactivate them).")
            in_use = self.users_with_role(role["id"])
            if in_use:
                raise RoleError(f"{in_use} user{'s' if in_use != 1 else ''} still have this role. Change their roles first.")
            if self.db is not None:
                self.db.run("delete from roles where id = %s", (role["id"],))
            self.roles.pop(role["id"], None)
            self.role_permissions.pop(role["id"], None)


# ============================================================================================ route rules

SELF_SERVICE = {("GET", "/api/auth/me"), ("PUT", "/api/auth/me"), ("POST", "/api/auth/password"),
                ("POST", "/api/auth/logout"), ("GET", "/api/projects"), ("GET", "/api/platforms"),
                ("POST", "/api/auth/me/avatar"), ("DELETE", "/api/auth/me/avatar"),
                # personal access tokens for Claude (MCP): everyone manages their own
                ("GET", "/api/tokens"), ("POST", "/api/tokens"), ("POST", "/api/tokens/revoke")}

ROUTES: list[tuple[str, str, str]] = [
    ("POST", r"/api/keywords", "RESEARCH_KEYWORDS_RUN"),
    ("POST", r"/api/keywords/xlsx", "RESEARCH_KEYWORDS_VIEW"),
    ("POST", r"/api/ai-questions", "RESEARCH_KEYWORDS_RUN"),
    ("GET", r"/api/searches", "RESEARCH_KEYWORDS_VIEW"),
    ("GET", r"/api/searches/[^/]+", "RESEARCH_KEYWORDS_VIEW"),
    ("DELETE", r"/api/searches/[^/]+", "RESEARCH_KEYWORDS_DELETE"),
    ("POST", r"/api/plan", "CAMPAIGNS_CALENDAR_RUN"),
    ("POST", r"/api/plan/xlsx", "CAMPAIGNS_CALENDAR_VIEW"),
    ("POST", r"/api/brief", "CAMPAIGNS_CALENDAR_RUN"),
    ("GET", r"/api/calendars", "CAMPAIGNS_CALENDAR_VIEW"),
    ("GET", r"/api/calendars/[^/]+", "CAMPAIGNS_CALENDAR_VIEW"),
    ("GET", r"/api/calendars/[^/]+/xlsx", "CAMPAIGNS_CALENDAR_VIEW"),
    ("DELETE", r"/api/calendars/[^/]+", "CAMPAIGNS_CALENDAR_RUN"),
    ("PATCH", r"/api/calendars/[^/]+/items/[^/]+", "CAMPAIGNS_CALENDAR_RUN"),
    ("POST", r"/api/trends", "RESEARCH_TRENDS_RUN"),
    ("GET", r"/api/trending", "RESEARCH_TRENDS_VIEW"),
    ("POST", r"/api/regional", "CAMPAIGNS_PLANNER_RUN"),
    ("POST", r"/api/campaign", "CAMPAIGNS_PLANNER_RUN"),
    ("POST", r"/api/campaign/blog", "CAMPAIGNS_PLANNER_RUN"),
    ("PUT", r"/api/campaigns/[^/]+/items/[^/]+/article", "CAMPAIGNS_PLANNER_RUN"),
    ("GET", r"/api/campaigns", "CAMPAIGNS_PLANNER_VIEW"),
    ("GET", r"/api/campaigns/[^/]+", "CAMPAIGNS_PLANNER_VIEW"),
    ("DELETE", r"/api/campaigns/[^/]+", "CAMPAIGNS_PLANNER_RUN"),
    ("GET", r"/api/blog-plans", "CAMPAIGNS_BLOGS_VIEW"),
    ("GET", r"/api/blog-plans/[^/]+", "CAMPAIGNS_BLOGS_VIEW"),
    ("POST", r"/api/blog-plans", "CAMPAIGNS_BLOGS_RUN"),
    ("GET", r"/api/blog-plans/[^/]+/skill", "CAMPAIGNS_BLOGS_VIEW"),
    ("GET", r"/api/blog-plans/[^/]+/excel", "CAMPAIGNS_BLOGS_VIEW"),
    ("DELETE", r"/api/blog-plans/[^/]+/items/[^/]+", "CAMPAIGNS_BLOGS_DELETE"),
    ("DELETE", r"/api/blog-plans/[^/]+", "CAMPAIGNS_BLOGS_DELETE"),
    ("POST", r"/api/search", "RESEARCH_SOCIAL_RUN"),
    ("GET", r"/api/manual-answers", "RESEARCH_SOCIAL_VIEW"),
    ("PUT", r"/api/manual-answers", "RESEARCH_SOCIAL_RUN"),
    ("POST", r"/api/open-answers", "RESEARCH_SOCIAL_RUN"),
    ("GET", r"/api/youtube/account", "CAMPAIGNS_REPLIES_VIEW"),
    ("GET", r"/api/youtube/connect", "USERS_PROJECTS_UPDATE"),
    ("GET", r"/api/youtube/callback", "USERS_PROJECTS_UPDATE"),
    ("DELETE", r"/api/youtube/account", "USERS_PROJECTS_UPDATE"),
    ("GET", r"/api/analytics/account", "OPTIMIZATION_ANALYTICS_VIEW"),
    ("GET", r"/api/analytics/report", "OPTIMIZATION_ANALYTICS_VIEW"),
    ("GET", r"/api/analytics/properties", "OPTIMIZATION_ANALYTICS_VIEW"),
    ("GET", r"/api/analytics/connect", "USERS_PROJECTS_UPDATE"),
    ("PUT", r"/api/analytics/property", "USERS_PROJECTS_UPDATE"),
    ("DELETE", r"/api/analytics/account", "USERS_PROJECTS_UPDATE"),
    ("GET", r"/api/replies", "CAMPAIGNS_REPLIES_VIEW"),
    ("POST", r"/api/replies", "CAMPAIGNS_REPLIES_CREATE"),
    ("POST", r"/api/replies/[^/]+/draft", "CAMPAIGNS_REPLIES_UPDATE"),
    ("PUT", r"/api/replies/[^/]+", "CAMPAIGNS_REPLIES_UPDATE"),
    ("POST", r"/api/replies/[^/]+/approve", "CAMPAIGNS_REPLIES_APPROVE"),
    ("POST", r"/api/replies/[^/]+/post", "CAMPAIGNS_REPLIES_POST"),
    ("POST", r"/api/replies/[^/]+/mark-posted", "CAMPAIGNS_REPLIES_POST"),
    ("DELETE", r"/api/replies/[^/]+", "CAMPAIGNS_REPLIES_DELETE"),
    ("POST", r"/api/audit", "OPTIMIZATION_AUDIT_RUN"),
    ("GET", r"/api/audits", "OPTIMIZATION_AUDIT_VIEW"),
    ("GET", r"/api/audits/[^/]+", "OPTIMIZATION_AUDIT_VIEW"),
    ("DELETE", r"/api/audits/[^/]+", "OPTIMIZATION_AUDIT_DELETE"),
    ("POST", r"/api/projects", "USERS_PROJECTS_CREATE"),
    ("GET", r"/api/projects/[^/]+", "USERS_PROJECTS_VIEW"),
    ("PATCH", r"/api/projects/[^/]+", "USERS_PROJECTS_UPDATE"),
    ("POST", r"/api/projects/[^/]+/image", "USERS_PROJECTS_UPDATE"),
    ("DELETE", r"/api/projects/[^/]+/image", "USERS_PROJECTS_UPDATE"),
    ("DELETE", r"/api/projects/[^/]+", "USERS_PROJECTS_DELETE"),
    ("GET", r"/api/users", "USERS_USERS_VIEW"),
    ("POST", r"/api/users", "USERS_USERS_CREATE"),
    ("PATCH", r"/api/users/[^/]+", "USERS_USERS_UPDATE"),
    ("POST", r"/api/users/[^/]+/password", "USERS_USERS_UPDATE"),
    ("DELETE", r"/api/users/[^/]+", "USERS_USERS_DELETE"),
    ("GET", r"/api/roles/[^/]+/permissions", "USERS_ROLES_VIEW"),
    ("PUT", r"/api/roles/[^/]+/permissions", "USERS_ROLES_ASSIGN_PERMISSION"),
    ("POST", r"/api/roles", "USERS_ROLES_CREATE"),
    ("PATCH", r"/api/roles/[^/]+", "USERS_ROLES_UPDATE"),
    ("DELETE", r"/api/roles/[^/]+", "USERS_ROLES_DELETE"),
]
_COMPILED = [(m, re.compile(rf"^{p}/?$"), tag) for m, p, tag in ROUTES]
# the role list is needed both to manage roles and to give people roles on the Users page
ANY_OF = {("GET", "/api/rbac"): {"USERS_USERS_VIEW", "USERS_ROLES_VIEW"},
          ("GET", "/api/roles"): {"USERS_USERS_VIEW", "USERS_ROLES_VIEW"},
          # saved Social listening runs: listed on Social listening and offered in the Blog planner
          ("GET", "/api/social-runs"): {"RESEARCH_SOCIAL_VIEW", "CAMPAIGNS_BLOGS_VIEW"}}


def required(method: str, path: str) -> set[str] | None:
    """Tags of which the user needs at least one; empty set = any signed-in user; None = no rule (refused)."""
    if (method, path) in SELF_SERVICE:
        return set()
    if method in ("GET", "DELETE") and re.fullmatch(r"/api/jobs/[^/]+", path):
        return set()  # a background job: only the account that started it (through a permitted route) can see it
    if (method, path) in ANY_OF:
        return ANY_OF[(method, path)]
    for m, pattern, tag in _COMPILED:
        if m == method and pattern.match(path):
            return {tag}
    return None


def _saving(method):
    """Mutating RbacStore methods write the JSON file afterwards (file mode only)."""
    def wrapper(self, *args, **kwargs):
        result = method(self, *args, **kwargs)
        self._snapshot()
        return result
    wrapper.__name__, wrapper.__doc__ = method.__name__, method.__doc__
    return wrapper


for _name in ("set_user_roles", "forget_user", "create_role", "update_role", "set_role_permissions", "delete_role"):
    setattr(RbacStore, _name, _saving(getattr(RbacStore, _name)))
