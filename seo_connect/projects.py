"""Projects (Meta-style workspaces): each brand keeps its own searches, audits, reply queue and settings.

A project holds its brand settings (brand name used in replies and NMC checks, website, own-brand and competitor
terms) and its own posting accounts (Facebook/Instagram page token; YouTube is connected per project in the UI).
The default project is the only one that may use the posting accounts configured in .env, so a reply written for
another brand can never go out from the default brand's pages.
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings

DEFAULT_PROJECT = "indira-ivf"
# What each brand does: drives the AI prompts, the planner topic and every example/placeholder in the UI.
PROFILES = {
    DEFAULT_PROJECT: {"specialty": "IVF and fertility care", "specialist": "fertility specialist",
                      "sample_keywords": ["ivf", "iui", "pcos"]},
    "abha-surgy": {"specialty": "IVF and fertility care", "specialist": "fertility specialist",
                   "sample_keywords": ["ivf", "iui", "pcos"]},  # Abha's main business is IVF
}
SEED = [
    {"id": DEFAULT_PROJECT, "name": "Indira IVF", "brand_name": "Indira IVF", "website": "https://www.indiraivf.com",
     "own_brand_terms": ["indira"], "competitor_terms": [], "color": "violet", "default": True, **PROFILES[DEFAULT_PROJECT]},
    {"id": "abha-surgy", "name": "Abha Surgy", "brand_name": "Abha Surgy Centre", "website": "https://www.abhasurgy.com",
     "own_brand_terms": ["abha"], "competitor_terms": [], "color": "orange", "default": False, **PROFILES["abha-surgy"]},
]
# From abhasurgy.com (contact page and footer) and the Marketing Agent's website doctor list, checked 2026-11-17.
CLINIC_FACTS = {"abha-surgy": """Abha Surgy Centre (Abha Surgy Healthcare Private Limited, ASHPL). Fertility, IVF and gynaecology care in Kolkata since 1995. Part of the Indira IVF family. NABH certified.

Centres
- Behala: 149/4, Biren Roy Road West, Sarsuna, Near Diamond City West, Kolkata 700061, West Bengal
- Rash Behari: 131A, Rash Behari Avenue, Dover Terrace, 1st Floor, Gariahat, Kolkata 700029, West Bengal

Contact
- Phone: +91 98310 95626 / +91 98314 71220
- Patients from Bangladesh: +91 79803 31296
- Email: care@abhasurgy.com (WhatsApp also available)
- Book or ask a question: https://www.abhasurgy.com/contact (book a consultation: https://www.abhasurgy.com/contact/book-consultation)
- Hours: Monday to Saturday, 9 AM to 7 PM

Services
- IVF and fertility treatment, gynaecology, obstetrics (pregnancy care)
- Counselling: offered before and during treatment; can be booked as its own consultation ("Counselling" on the booking form)
- Overseas patients (Bangladesh, Sri Lanka, Nepal, Bhutan): medical visa guidance, travel planning and language interpretation
- The website is available in English and Bengali
- Not stated publicly: the exact languages each counsellor speaks (say "ask when you book" instead of listing languages)

Doctors (name | Bengali name | role | qualifications | experience)
- Dr. Bani Kumar Mitra | ডা. বাণী কুমার মিত্র | Founder & Chief Consultant, specialist in reproductive medicine and gynaecology | FRCOG, DNBE, DGO, MBBS | 35 years
- Dr. Konkon Das Mitra | ডা. কঙ্কণ দাস মিত্র | Co-Founder & Director, IVF Program | MBBS, Masters in Embryology |
- Dr. Rekha Maity | ডা. রেখা মাইতি | Senior Consultant | MBBS | 20 years
- Dr. Nilotpal Roy | ডা. নীলোৎপল রায় | Consultant Obstetrician | MBBS, MS (Obstetrics & Gynaecology) | 20 years
- Dr. Sourav Bhuin | ডা. সৌরভ ভুঁইন | Consultant, Gynaecology | MBBS, MS (Obstetrics & Gynaecology) |
Registration numbers (SMC/NMR) are not on file: whenever a doctor is named, write "Reg. No. [SMC/NMR NO.]" for the team to fill."""}
GENERIC_PROFILE = {"specialty": "healthcare", "specialist": "doctor", "sample_keywords": []}
COLORS = ("violet", "orange", "teal", "blue", "pink", "green")
SECRET_FIELDS = ("meta_page_access_token",)


class ProjectError(ValueError):
    """A project change the rules refuse (shown to the user as is)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _terms(value: Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,\n]", value)
    return [t.strip().lower() for t in (value or []) if str(t).strip()][:30]


def public(project: dict[str, Any]) -> dict[str, Any]:
    """What the browser may see: secrets are replaced by whether they're set (and their last 4 characters)."""
    out = {k: v for k, v in project.items() if k not in SECRET_FIELDS}
    for k in SECRET_FIELDS:
        secret = project.get(k) or ""
        out[f"{k}_set"] = bool(secret)
        out[f"{k}_hint"] = f"…{secret[-4:]}" if len(secret) > 8 else ""
    return out


class ProjectStore:
    def __init__(self, path: Path | None = None, table: Any = None, *, seed: bool = True) -> None:
        self.path = None if table is not None else path
        self.table = table
        self._lock = threading.Lock()
        self._items: dict[str, dict[str, Any]] = {}
        if table is not None:
            self._items = table.load()
        elif path and path.exists():
            self._items = {p["id"]: p for p in json.loads(path.read_text(encoding="utf-8"))}
        if seed and not self._items:
            for p in SEED:
                self._items[p["id"]] = {**p, "created_at": _now(), "created_by": "system"}
            self._write()
        # projects saved before specialties existed get their brand's profile once
        filled = False
        for pid, profile in PROFILES.items():
            project = self._items.get(pid)
            if project and not project.get("specialty"):
                project.update({k: v for k, v in profile.items() if not project.get(k)})
                filled = True
        for pid, facts in CLINIC_FACTS.items():  # the clinic's public details, once (editable in Projects)
            project = self._items.get(pid)
            if project and "clinic_facts" not in project:
                project["clinic_facts"] = facts
                filled = True
        if filled:
            self._write()

    def list(self) -> list[dict[str, Any]]:
        return sorted(self._items.values(), key=lambda p: (not p.get("default"), p["name"].lower()))

    def get(self, project_id: str) -> dict[str, Any]:
        return self._items[project_id]  # KeyError -> 404

    def find(self, project_id: str | None) -> dict[str, Any] | None:
        return self._items.get(project_id or "")

    @property
    def default_id(self) -> str:
        return next((p["id"] for p in self._items.values() if p.get("default")), next(iter(self._items), DEFAULT_PROJECT))

    def create(self, fields: dict[str, Any], by: str | None = None) -> dict[str, Any]:
        name = " ".join((fields.get("name") or "").split())
        if not 2 <= len(name) <= 60:
            raise ProjectError("Project name must be 2 to 60 characters.")
        with self._lock:
            if any(p["name"].lower() == name.lower() for p in self._items.values()):
                raise ProjectError("A project with this name already exists.")
            base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "project"
            pid, n = base, 2
            while pid in self._items:
                pid, n = f"{base}-{n}", n + 1
            project = {"id": pid, "name": name, "default": False, "created_at": _now(), "created_by": by,
                       "color": COLORS[len(self._items) % len(COLORS)]}
            project.update(self._clean(fields))
            project["name"] = name
            self._items[pid] = project
            self._write()
            return project

    def update(self, project_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            project = self.get(project_id)
            if "name" in fields and fields["name"] is not None:
                name = " ".join(fields["name"].split())
                if not 2 <= len(name) <= 60:
                    raise ProjectError("Project name must be 2 to 60 characters.")
                if any(p["name"].lower() == name.lower() and p["id"] != project_id for p in self._items.values()):
                    raise ProjectError("A project with this name already exists.")
                project["name"] = name
            project.update(self._clean(fields))
            project["updated_at"] = _now()
            self._write()
            return project

    def set_image(self, project_id: str, url: str | None) -> dict[str, Any]:
        """Project image link (S3), or None to remove it."""
        with self._lock:
            project = self.get(project_id)
            project["image"] = url
            project["updated_at"] = _now()
            self._write()
            return project

    def delete(self, project_id: str, items_inside: int) -> None:
        with self._lock:
            project = self.get(project_id)
            if project.get("default"):
                raise ProjectError("The default project can't be deleted.")
            if items_inside:
                raise ProjectError(f"This project still has {items_inside} saved item(s) (searches, calendars, campaigns, blog plans, "
                                   "social listening runs, replies or audits). "
                                   "Delete them first.")
            del self._items[project_id]
            self._write()

    @staticmethod
    def _clean(fields: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if fields.get("brand_name") is not None:
            out["brand_name"] = " ".join(fields["brand_name"].split())[:80]
        if fields.get("website") is not None:
            site = fields["website"].strip()
            if site and not re.match(r"^https://[^\s/]+\.[^\s]+$", site):
                raise ProjectError("Website must be a full https:// address.")
            out["website"] = site
        for key in ("own_brand_terms", "competitor_terms"):
            if fields.get(key) is not None:
                out[key] = _terms(fields[key])
        if fields.get("specialty") is not None:
            out["specialty"] = " ".join(fields["specialty"].split())[:80]
        if fields.get("specialist") is not None:
            out["specialist"] = " ".join(fields["specialist"].split())[:60]
        if fields.get("sample_keywords") is not None:
            out["sample_keywords"] = _terms(fields["sample_keywords"])[:10]
        if fields.get("clinic_facts") is not None:  # address, phones, hours, doctors: what content may state as fact
            out["clinic_facts"] = "\n".join(line.rstrip() for line in str(fields["clinic_facts"]).strip().splitlines())[:6000]
        if fields.get("color") in COLORS:
            out["color"] = fields["color"]
        if fields.get("meta_page_access_token") is not None:  # "" clears it; omitted keeps it
            token = fields["meta_page_access_token"].strip()
            if token and not re.fullmatch(r"[A-Za-z0-9_\-|.]{20,600}", token):
                raise ProjectError("That doesn't look like a Meta page access token.")
            out["meta_page_access_token"] = token
        return out

    def _write(self) -> None:
        if self.table is not None:
            self.table.sync(self._items)
            return
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(list(self._items.values()), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


def project_settings(base: Settings, project: dict[str, Any] | None, youtube_token: str | None) -> Settings:
    """The settings a request runs with: the project's brand and accounts on top of the server's settings.

    Only the default project may fall back to the posting accounts in .env; any other project posts only through
    accounts connected for it.
    """
    if project is None:
        return base
    own_default = bool(project.get("default"))
    return replace(
        base,
        brand_name=project.get("brand_name") or (base.brand_name if own_default else project["name"]),
        specialty=project.get("specialty") or (base.specialty if own_default else GENERIC_PROFILE["specialty"]),
        specialist=project.get("specialist") or (base.specialist if own_default else GENERIC_PROFILE["specialist"]),
        own_brand_terms=tuple(project.get("own_brand_terms") or (base.own_brand_terms if own_default else ())),
        competitor_terms=tuple(project.get("competitor_terms") or (base.competitor_terms if own_default else ())),
        meta_page_access_token=project.get("meta_page_access_token") or (base.meta_page_access_token if own_default else None),
        youtube_oauth_refresh_token=youtube_token or (base.youtube_oauth_refresh_token if own_default else None),
        reddit_username=base.reddit_username if own_default else None,
        reddit_password=base.reddit_password if own_default else None,
    )
