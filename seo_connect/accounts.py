"""Accounts and sign-in sessions for the web UI.

Passwords are hashed with scrypt (standard library). Sessions are random tokens held in memory, so a restart
signs everyone out; only a SHA-256 of each token is kept. Accounts are created by an admin (or by
scripts/create_user.py for the first one); nobody can sign themselves up.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SUPER_ADMIN = "super_admin"
ALL_PROJECTS = "*"
LEGACY_ROLES = {"admin": SUPER_ADMIN, "member": "marketer"}  # before roles & permissions


def upgrade(user: dict[str, Any]) -> dict[str, Any]:
    """Accounts created before roles & projects: admin -> Super Admin, member -> Marketer, all projects."""
    if "roles" not in user:
        user["roles"] = [LEGACY_ROLES.get(user.get("role"), "marketer")]
        user.setdefault("projects", [ALL_PROJECTS])
    user.pop("role", None)
    user.setdefault("projects", [ALL_PROJECTS])
    return user


def is_super_admin(user: dict[str, Any] | None) -> bool:
    """With the RBAC tables, the store sets is_super_admin from the role types; otherwise the old role code."""
    if not user:
        return False
    if "is_super_admin" in user:
        return bool(user["is_super_admin"])
    return SUPER_ADMIN in user.get("roles", [])


def can_open(user: dict[str, Any] | None, project_id: str) -> bool:
    """Super Admin opens every project; everyone else opens the projects ticked on their account."""
    mine = (user or {}).get("projects", [])
    return bool(user) and (is_super_admin(user) or ALL_PROJECTS in mine or project_id in mine)
MIN_PASSWORD = 8
MAX_PASSWORD = 128
SESSION_SECONDS = 12 * 3600
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60

_EMAIL = re.compile(r"^[^@\s<>]{1,64}@[^@\s<>]{1,190}\.[A-Za-z]{2,24}$")
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}


class AccountError(ValueError):
    """A request the account rules refuse (shown to the user as is)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt${n}${r}${p}${salt}${digest}".format(
        **_SCRYPT, salt=base64.b64encode(salt).decode(), digest=base64.b64encode(digest).decode())


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


# Compared against when the email is unknown, so a wrong email takes as long as a wrong password.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def check_password_rules(password: str) -> None:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    if not (re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
        raise AccountError("Password must contain at least one letter and one number.")


def normalise_email(email: str) -> str:
    email = email.strip().lower()
    if not _EMAIL.match(email):
        raise AccountError("Enter a valid email address.")
    return email


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not 2 <= len(name) <= 80 or re.search(r"[\x00-\x1f<>]", name):
        raise AccountError("Name must be 2 to 80 characters.")
    return name


def public(user: dict[str, Any]) -> dict[str, Any]:
    """What the API returns about an account: never the password hash."""
    return {k: v for k, v in user.items() if k != "password_hash"}


class UserStore:
    """Accounts in a JSON file (no file = in memory only, for tests)."""

    def __init__(self, path: Path | None = None, table: Any = None, rbac: Any = None) -> None:
        self.path = path
        self.table = table  # seo_connect.db.Table: accounts live in PostgreSQL instead of a file
        self.rbac = rbac  # seo_connect.rbac.RbacStore: roles live in user_roles (like the marketing agent)
        self._users: dict[str, dict[str, Any]] = {}
        self._mtime: float | None = None
        self._version: Any = None
        self._checked_at = 0.0
        self._reload()

    def _reload(self) -> None:
        """Pick up accounts written by another process (scripts/create_user.py while the server runs)."""
        if self.table is not None:
            now = time.time()
            if self._version is not None and now - self._checked_at < 2:
                return  # at most one cheap "anything changed?" query every 2 seconds
            self._checked_at = now
            version = self.table.version()
            if version != self._version:
                self._users = {k: self._attach(upgrade(u)) for k, u in self.table.load().items()}
                self._version = version
            return
        if not (self.path and self.path.exists()):
            return
        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return
        self._users = {u["id"]: self._attach(upgrade(u)) for u in json.loads(self.path.read_text(encoding="utf-8"))}
        self._mtime = mtime

    def _attach(self, user: dict[str, Any]) -> dict[str, Any]:
        """Roles from user_roles; accounts from before the RBAC tables are moved there once."""
        if self.rbac is None:
            return user
        ids = self.rbac.user_role_ids(user["id"])
        if not ids and user.get("roles"):
            try:
                ids = self.rbac.resolve(user["roles"])
            except ValueError:
                ids = self.rbac.resolve(["marketer"])
            self.rbac.set_user_roles(user["id"], ids)
        user["roles"] = ids
        user["is_super_admin"] = self.rbac.is_super_admin(ids)
        if user["is_super_admin"]:
            user["projects"] = [ALL_PROJECTS]  # Super Admin always has every project
        return user

    def _role_ids(self, refs: list[Any]) -> list[Any]:
        if self.rbac is None:
            return list(dict.fromkeys(refs))
        try:
            return self.rbac.resolve(refs)
        except ValueError as exc:
            raise AccountError(str(exc)) from exc

    # ------------------------------------------------------------ reads
    def count(self) -> int:
        self._reload()
        return len(self._users)

    def list(self) -> list[dict[str, Any]]:
        self._reload()
        return sorted((public(u) for u in self._users.values()), key=lambda u: u["created_at"])

    def with_role(self, role_id: Any) -> int:
        self._reload()
        return sum(1 for u in self._users.values() if role_id in u.get("roles", []))

    def get(self, user_id: str) -> dict[str, Any]:
        self._reload()
        return self._users[user_id]  # KeyError -> 404 in the API

    def find(self, user_id: str | None) -> dict[str, Any] | None:
        self._reload()
        return self._users.get(user_id) if user_id else None

    def by_email(self, email: str) -> dict[str, Any] | None:
        self._reload()
        email = email.strip().lower()
        return next((u for u in self._users.values() if u["email"] == email), None)

    def authenticate(self, email: str, password: str) -> dict[str, Any] | None:
        user = self.by_email(email)
        ok = check_password(password, user["password_hash"] if user else _DUMMY_HASH)
        if not (user and ok and user["active"]):
            return None
        user["last_login_at"] = _now()
        self._write()
        return user

    # ------------------------------------------------------------ writes
    def create(self, *, email: str, name: str, password: str, roles: list[str] | None = None,
               projects: list[str] | None = None, role: str | None = None,
               created_by: str | None = None) -> dict[str, Any]:
        email = normalise_email(email)
        if self.by_email(email):
            raise AccountError("An account with this email already exists.")
        roles = self._role_ids(roles or ([LEGACY_ROLES.get(role, role)] if role else ["marketer"]))
        if not roles:
            raise AccountError("Give the account at least one role.")
        projects = list(dict.fromkeys(projects or [ALL_PROJECTS]))
        check_password_rules(password)
        user = {"id": uuid.uuid4().hex[:12], "email": email, "name": _clean_name(name), "roles": roles,
                "projects": projects, "active": True, "password_hash": hash_password(password), "created_at": _now(),
                "created_by": created_by, "last_login_at": None, "password_changed_at": _now()}
        self._users[user["id"]] = user
        if self.rbac is not None:
            self.rbac.set_user_roles(user["id"], roles)
            user["is_super_admin"] = self.rbac.is_super_admin(roles)
        if is_super_admin(user):
            user["projects"] = [ALL_PROJECTS]  # Super Admin always has every project
        self._write()
        return user

    def update(self, user_id: str, *, acting_id: str, name: str | None = None, roles: list[str] | None = None,
               projects: list[str] | None = None, active: bool | None = None, role: str | None = None) -> dict[str, Any]:
        user = self.get(user_id)
        if role is not None and roles is None:
            roles = [LEGACY_ROLES.get(role, role)]
        if roles is not None:
            roles = self._role_ids(roles)
            if not roles:
                raise AccountError("Give the account at least one role.")
        will_be_super = (self.rbac.is_super_admin(roles) if self.rbac is not None else SUPER_ADMIN in roles) if roles is not None else None
        losing_super = is_super_admin(user) and roles is not None and not will_be_super
        if user_id == acting_id and (losing_super or active is False):
            raise AccountError("You can't remove your own Super Admin role or disable your own account.")
        if is_super_admin(user) and user["active"] and (losing_super or active is False) and self._active_admins() <= 1:
            raise AccountError("At least one active Super Admin is required.")
        new_projects = (list(dict.fromkeys(projects)) or [ALL_PROJECTS]) if projects is not None else None
        if will_be_super if will_be_super is not None else is_super_admin(user):
            new_projects = [ALL_PROJECTS]  # Super Admin always has every project
        if name is not None:
            user["name"] = _clean_name(name)
        if roles is not None:
            user["roles"] = roles
            if self.rbac is not None:
                self.rbac.set_user_roles(user_id, roles)
                user["is_super_admin"] = bool(will_be_super)
        if new_projects is not None:
            user["projects"] = new_projects
        if active is not None:
            user["active"] = active
        self._write()
        return user

    def set_image(self, user_id: str, url: str | None) -> dict[str, Any]:
        """Profile photo link (S3), or None to remove it."""
        user = self.get(user_id)
        user["image"] = url
        self._write()
        return user

    def set_password(self, user_id: str, password: str) -> dict[str, Any]:
        user = self.get(user_id)
        check_password_rules(password)
        user["password_hash"] = hash_password(password)
        user["password_changed_at"] = _now()
        self._write()
        return user

    def change_own_password(self, user_id: str, current: str, new: str) -> dict[str, Any]:
        if not check_password(current, self.get(user_id)["password_hash"]):
            raise AccountError("Current password is wrong.")
        if current == new:
            raise AccountError("Choose a password different from the current one.")
        return self.set_password(user_id, new)

    def delete(self, user_id: str, *, acting_id: str) -> None:
        user = self.get(user_id)
        if user_id == acting_id:
            raise AccountError("You can't delete your own account.")
        if is_super_admin(user) and user["active"] and self._active_admins() <= 1:
            raise AccountError("At least one active Super Admin is required.")
        del self._users[user_id]
        if self.rbac is not None:
            self.rbac.forget_user(user_id)
        self._write()

    def _active_admins(self) -> int:
        return sum(1 for u in self._users.values() if is_super_admin(u) and u["active"])

    def _write(self) -> None:
        if self.table is not None:
            self.table.sync(self._users)
            self._version, self._checked_at = self.table.version(), time.time()
            return
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(list(self._users.values()), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)
        self._mtime = self.path.stat().st_mtime  # our own write isn't a change to reload


@dataclass
class Sessions:
    """Signed-in browsers: token hash -> (user id, expiry). In memory only."""
    lifetime: int = SESSION_SECONDS
    _items: dict[str, tuple[str, float]] = field(default_factory=dict)

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def create(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        self._items[self._key(token)] = (user_id, time.time() + self.lifetime)
        self._prune()
        return token

    def user_id(self, token: str | None) -> str | None:
        if not token:
            return None
        item = self._items.get(self._key(token))
        if not item:
            return None
        if item[1] < time.time():
            self._items.pop(self._key(token), None)
            return None
        return item[0]

    def revoke(self, token: str | None) -> None:
        if token:
            self._items.pop(self._key(token), None)

    def revoke_user(self, user_id: str, keep: str | None = None) -> None:
        """Sign a user out everywhere (optionally keeping the current browser)."""
        keep_key = self._key(keep) if keep else None
        for key in [k for k, (uid, _) in self._items.items() if uid == user_id and k != keep_key]:
            del self._items[key]

    def _prune(self) -> None:
        now = time.time()
        for key in [k for k, (_, exp) in self._items.items() if exp < now]:
            del self._items[key]


@dataclass
class LoginThrottle:
    """Locks an email for LOCK_SECONDS after MAX_FAILURES wrong passwords in a row."""
    _failures: dict[str, list[float]] = field(default_factory=dict)

    def locked_for(self, email: str) -> int:
        recent = [t for t in self._failures.get(email.strip().lower(), []) if t > time.time() - LOCK_SECONDS]
        if len(recent) < MAX_FAILURES:
            return 0
        return max(1, int(recent[-MAX_FAILURES] + LOCK_SECONDS - time.time()))

    def failed(self, email: str) -> None:
        key = email.strip().lower()
        cutoff = time.time() - LOCK_SECONDS
        self._failures[key] = [t for t in self._failures.get(key, []) if t > cutoff] + [time.time()]
        if len(self._failures) > 10_000:  # bound memory against junk emails
            self._failures.clear()

    def succeeded(self, email: str) -> None:
        self._failures.pop(email.strip().lower(), None)
