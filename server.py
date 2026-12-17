"""Local web UI for the aggregator.

    python server.py                 # http://127.0.0.1:8000
    python server.py --port 9000 --open

Everyone signs in. Admins add accounts from the Users page; create the first admin with
    python scripts/create_user.py --admin
It binds to 127.0.0.1 by default; put it behind nginx with HTTPS before exposing it to a network.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import asyncio
import base64
import contextlib
import logging
import os
import json
import re
import time
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from typing import Any, Literal

from seo_connect import ALL_PLATFORMS, Aggregator, SearchRequest, Settings, use_system_certificates
from seo_connect.http import FetchError
from seo_connect.export import keywords_to_answersocrates_xlsx, plan_to_xlsx
from seo_connect.keywords import KeywordEngine, KeywordRequest
from seo_connect.planner import CHANNELS, DEFAULT_CADENCE, FUNNEL_STAGES, build_calendar
from seo_connect.calendars import CalendarStore, apply_posts, brief_guide, new_calendar, post_view, progress
from seo_connect.calendars import MAX_POSTS_PER_SAVE, update_item
from seo_connect.aiquestions import ai_assistant_questions
from seo_connect.campaign import CAMPAIGN_CHANNELS, build_campaign, campaign_trends, compact_social, compact_trends
from seo_connect.geo import TerritoryError, territory_from
from seo_connect.regional import resolve_place
from seo_connect.regional_research import regional_brief
from seo_connect.trending import dummy_trending, trending_now
from seo_connect.trends import TrendsError, dummy_trends, google_trends
from seo_connect.siteaudit import AuditError, audit_site
from seo_connect import db as database, regional_research, trends as trends_module
from seo_connect.scriptgen import SYSTEM_PROMPT, ScriptGenError, for_institution, generate_content
from seo_connect import blogwriter
from seo_connect.blogplans import DEFAULT_MIX, FUNNELS, BlogPlanStore, new_plan, on_topic, pick_topics, plan_topics
from seo_connect.blogskill import LANG_NAMES, build_skill, collect_serp, excel_template, skill_name
from seo_connect.http import HttpClient
from seo_connect.serp import SerpClient
from seo_connect.socialruns import SocialRunStore, compact as compact_run
from seo_connect.campaigns import CampaignStore, prepare as prepare_campaign
from seo_connect.apitokens import ApiTokenStore, TokenError, public as token_public
from seo_connect.mcpserver import McpServer, Tool, ToolError
from seo_connect.jobs import JobError, Jobs
from seo_connect.planner import clean_keyword, is_foreign
from seo_connect.manual_answers import MAX_ANSWER_CHARS, MAX_ANSWERS_PER_QUESTION, ManualAnswers, scoped
from seo_connect.answer_writer import AiAnswers, answers_for
from seo_connect.youtube_account import (PendingSignIns, YouTubeAccount, YouTubeAuthError, auth_url,
                                            client_configured, exchange, start_loopback)
from seo_connect import analytics as ga
from seo_connect.utils import utc_now_iso
from seo_connect.publishers import capabilities
from seo_connect.replies import ReplyError, ReplyQueue, draft_reply
from seo_connect.store import SearchStore
from seo_connect.accounts import (ALL_PROJECTS, MAX_PASSWORD, SUPER_ADMIN, AccountError, LoginThrottle, Sessions,
                                     UserStore, can_open, is_super_admin, public)
from seo_connect import rbac
from seo_connect.rbac import RbacStore, RoleError
from seo_connect.storage import S3Storage, StorageError
from seo_connect.projects import ProjectError, ProjectStore, project_settings
from seo_connect.projects import public as project_public
from contextvars import ContextVar

UI_DIR = Path(__file__).parent / "ui"
USERS_FILE = Path(__file__).parent / "data" / "users.json"
SESSION_COOKIE = "ks_session"
# Reachable without signing in: who-am-I, sign-in and first-run setup. The page and its static files hold no data.
_PUBLIC_API = {"/api/auth/login", "/api/auth/me", "/api/auth/setup"}
# A request that came through a reverse proxy carries one of these; first-run setup refuses it.
_PROXY_HEADERS = ("x-forwarded-for", "x-real-ip", "forwarded")
DATA_DIR = Path(__file__).parent / "data" / "searches"
MANUAL_ANSWERS_FILE = Path(__file__).parent / "data" / "manual_answers.json"
REPLIES_FILE = Path(__file__).parent / "data" / "replies.json"
AI_ANSWERS_FILE = Path(__file__).parent / "data" / "ai_answers.json"
YOUTUBE_ACCOUNT_FILE = Path(__file__).parent / "data" / "youtube_account.json"
AUDITS_DIR = Path(__file__).parent / "data" / "audits"
ROLES_FILE = Path(__file__).parent / "data" / "roles.json"
PROJECTS_FILE = Path(__file__).parent / "data" / "projects.json"
# The project and its settings for the request being handled (set by the middleware, read by the routes).
CURRENT_PROJECT: ContextVar[str] = ContextVar("current_project", default="")
CURRENT_SETTINGS: ContextVar[Settings | None] = ContextVar("current_settings", default=None)
MCP_BASE: ContextVar[str] = ContextVar("mcp_base", default="")  # https://host of the MCP request
_HASHTAG = re.compile(r"^[0-9A-Za-z_]{1,100}$")
_HTTP_URL = r"^https?://"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}

# Scraped content is untrusted. The page renders it as text only, and this CSP is a second line of defence.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' https://fonts.googleapis.com; "
                               "font-src 'self' https://fonts.gstatic.com; script-src 'self'; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


class CalendarItemPatch(BaseModel):
    """A teammate's edit to one saved calendar post (module level: request models must resolve for FastAPI)."""
    model_config = {"extra": "forbid"}
    date: str | None = None
    title: str | None = Field(None, max_length=200)
    status: str | None = None
    owner: str | None = Field(None, max_length=80)
    brief: dict | None = None
    blog_article: dict | None = None


class CampaignArticleBody(BaseModel):
    """A written blog article kept with its campaign slot; null removes it."""
    article: dict | None = None


class PropertyBody(BaseModel):
    property_id: str = Field(min_length=1, max_length=40)


class SearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    platforms: list[str] = Field(default_factory=lambda: list(ALL_PLATFORMS), min_length=1)
    limit: int = Field(10, ge=1, le=50)
    comments: int = Field(10, ge=0, le=50)
    hashtags: list[str] = Field(default_factory=list, max_length=10)
    # Any place in India: state, district, city, area, tehsil / taluka or village.
    location: str | None = Field(None, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9 .,&'-]*$")
    time_range: Literal["day", "week", "month", "year"] | None = None
    order: Literal["relevance", "newest"] = "relevance"

    @field_validator("query")
    @classmethod
    def _strip_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be blank")
        return value.strip()

    @field_validator("platforms")
    @classmethod
    def _known_platforms(cls, value: list[str]) -> list[str]:
        unknown = [p for p in value if p not in ALL_PLATFORMS]
        if unknown:
            raise ValueError(f"unknown platform(s): {', '.join(unknown)}")
        return list(dict.fromkeys(value))

    @field_validator("hashtags")
    @classmethod
    def _clean_hashtags(cls, value: list[str]) -> list[str]:
        cleaned = [h.strip().lstrip("#") for h in value if h.strip().lstrip("#")]
        bad = [h for h in cleaned if not _HASHTAG.match(h)]
        if bad:
            raise ValueError(f"hashtags may only contain letters, digits and _: {', '.join(bad)}")
        return cleaned


class KeywordBody(BaseModel):
    keyword: str = Field(min_length=1, max_length=100)
    source: Literal["google", "youtube"] = "google"
    country: str = Field("us", pattern=r"^[A-Za-z]{2}$")
    language: str = Field("en", pattern=r"^[A-Za-z]{2,3}(-[A-Za-z]{2,4})?$")
    include_serp: bool = False
    region: str | None = Field(None, max_length=60, pattern=r"^[A-Za-z][A-Za-z0-9 .&'-]*$")


class PlanBody(KeywordBody):
    month: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    cadence: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_CADENCE))

    @field_validator("cadence")
    @classmethod
    def _valid_cadence(cls, value: dict[str, int]) -> dict[str, int]:
        unknown = set(value) - set(CHANNELS)
        if unknown:
            raise ValueError(f"unknown channel(s): {', '.join(sorted(unknown))}")
        if any(not 0 <= n <= 7 for n in value.values()):
            raise ValueError("posts per week must be between 0 and 7")
        if not any(value.values()):
            raise ValueError("pick at least one channel")
        return value

    funnel_mix: dict[str, int] | None = None  # percent per stage, e.g. {"TOFU": 40, "MOFU": 35, "BOFU": 25}

    @field_validator("funnel_mix")
    @classmethod
    def _valid_mix(cls, value: dict[str, int] | None) -> dict[str, int] | None:
        if value is None:
            return value
        if set(value) - set(FUNNEL_STAGES) or any(not 0 <= n <= 100 for n in value.values()):
            raise ValueError("funnel_mix takes TOFU, MOFU and BOFU, each 0-100")
        return value


class ScriptItem(BaseModel):
    """The calendar card to write. Only these fields reach the model."""
    date: str = Field(pattern=r"^20\d\d-\d\d-\d\d$")
    channel: Literal["blog", "youtube", "instagram", "facebook", "gbp"]
    channel_label: str = Field("", max_length=60)
    format: str = Field(max_length=40)
    keyword: str = Field(min_length=1, max_length=150)
    title: str = Field("", max_length=200)
    intent: str = Field("", max_length=30)
    funnel: str = Field("", max_length=30)
    hashtags: list[str] = Field(default_factory=list, max_length=20)
    event: dict | None = None


class ScriptBody(BaseModel):
    item: ScriptItem
    month: str | None = Field(None, pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    region: str | None = Field(None, max_length=60, pattern=r"^[A-Za-z][A-Za-z0-9 .&'-]*$")
    country: str = Field("in", pattern=r"^[A-Za-z]{2}$")
    language: str | None = Field(None, max_length=40, pattern=r"^[A-Za-z][A-Za-z ()-]*$")


_PLACE = r"^[A-Za-z][A-Za-z0-9 .,&'()/-]*$"


class TerritoryBody(BaseModel):
    zone: str | None = Field(None, max_length=40, pattern=_PLACE)
    state: str | None = Field(None, max_length=60, pattern=_PLACE)
    district: str | None = Field(None, max_length=80, pattern=_PLACE)
    subdistrict: str | None = Field(None, max_length=80, pattern=_PLACE)
    village: str | None = Field(None, max_length=80, pattern=_PLACE)


class RegionalBody(BaseModel):
    territory: TerritoryBody = Field(default_factory=TerritoryBody)
    month: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    channels: list[Literal["instagram", "youtube", "facebook", "blog", "gbp", "google_ads"]] = Field(min_length=1, max_length=6)
    refresh: bool = False


class StudioKeyword(BaseModel):
    """One Keyword research row, reduced to what the planner reads."""
    keyword: str = Field(min_length=1, max_length=120)
    label: str = Field("", max_length=30)
    intent: str = Field("", max_length=30)
    group: str = Field("", max_length=30)
    brand: Literal["own", "competitor"] | None = None
    position: int = Field(99, ge=0, le=999)


class SocialSentiment(BaseModel):
    average: float | None = Field(None, ge=-1, le=1)
    positive: int = Field(0, ge=0, le=1_000_000)
    neutral: int = Field(0, ge=0, le=1_000_000)
    negative: int = Field(0, ge=0, le=1_000_000)


class SocialInsights(BaseModel):
    """What one social listening run found, as the browser saved it."""
    query: str = Field(min_length=1, max_length=200)
    run_at: str = Field("", max_length=40)
    open_queries: list[str] = Field(default_factory=list, max_length=60)
    pain_points: list[str] = Field(default_factory=list, max_length=20)
    trending_topics: list[str] = Field(default_factory=list, max_length=20)
    sentiment: SocialSentiment | None = None

    @field_validator("open_queries", "pain_points")
    @classmethod
    def _short_texts(cls, value: list[str]) -> list[str]:
        return [t.strip()[:300] for t in value if t.strip()]

    @field_validator("trending_topics")
    @classmethod
    def _short_topics(cls, value: list[str]) -> list[str]:
        return [t.strip()[:60] for t in value if t.strip()]


class BlogBody(BaseModel):
    """One blog slot of a campaign plan (as returned by /api/campaign) + the plan context it was written for."""
    slot: dict[str, Any]
    month: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    territory: str = Field("", max_length=200)
    tone: str = Field("", max_length=600)
    language_plan: str = Field("", max_length=600)
    regional_hook: str = Field("", max_length=600)
    refresh: bool = False

    @field_validator("slot")
    @classmethod
    def _small_slot(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value, ensure_ascii=False, default=str)) > 20000:
            raise ValueError("slot is too large")
        if not str(value.get("title", "")).strip():
            raise ValueError("slot needs a title")
        return value


class BlogPlanBody(BaseModel):
    month: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    place: str | None = Field(None, max_length=60, pattern=r"^[A-Za-z][A-Za-z0-9 .&'-]*$")  # city / state, optional
    count: int = Field(30, ge=3, le=31)  # 30 = one blog a day for the month
    languages: list[str] = Field(default_factory=lambda: ["en", "bn"], max_length=3)
    mix: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_MIX))
    seeds: list[str] = Field(default_factory=list, max_length=5)  # default: the project's example keywords
    keywords: list[StudioKeyword] = Field(default_factory=list, max_length=300)  # Keyword calendar run (browser)
    search_ids: list[str] = Field(default_factory=list, max_length=3)  # saved Keyword research searches (server)
    social_run_ids: list[str] = Field(default_factory=list, max_length=3)  # saved Social listening runs (server)
    social: SocialInsights | None = None  # the latest Social listening run
    use_trends: bool = True  # Google Trends for the head keywords

    @field_validator("mix")
    @classmethod
    def _valid_mix(cls, value: dict[str, int]) -> dict[str, int]:
        if set(value) - set(FUNNELS) or any(not 0 <= v <= 100 for v in value.values()) or not sum(value.values()):
            raise ValueError("mix must give TOFU, MOFU and BOFU percentages")
        return {f: int(value.get(f, 0)) for f in FUNNELS}

    @field_validator("seeds")
    @classmethod
    def _clean_seeds(cls, value: list[str]) -> list[str]:
        return [s.strip()[:60] for s in value if s.strip()]

    @field_validator("languages")
    @classmethod
    def _known_languages(cls, value: list[str]) -> list[str]:
        langs = ["en", *[l for l in dict.fromkeys(value) if l in LANG_NAMES and l != "en"]]
        return langs[:3]


class CampaignBody(RegionalBody):
    channel: Literal["instagram", "youtube", "facebook", "blog", "gbp", "google_ads"]
    per_week: int = Field(3, ge=1, le=7)
    topic: str | None = Field(None, min_length=2, max_length=80)  # default: the project's specialty
    seed: str | None = Field(None, min_length=2, max_length=60)  # default: the project's first example keyword
    questions: list[str] = Field(default_factory=list, max_length=60)  # older clients; social replaces it
    keywords: list[StudioKeyword] = Field(default_factory=list, max_length=300)  # Keyword research results
    social: SocialInsights | None = None
    mix: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_MIX))  # funnel shares, as in the Blog planner

    @field_validator("mix")
    @classmethod
    def _valid_mix(cls, value: dict[str, int]) -> dict[str, int]:
        if set(value) - set(FUNNELS) or any(not 0 <= v <= 100 for v in value.values()) or not sum(value.values()):
            raise ValueError("mix must give TOFU, MOFU and BOFU percentages")
        return {f: int(value.get(f, 0)) for f in FUNNELS}

    @field_validator("questions")
    @classmethod
    def _short_questions(cls, value: list[str]) -> list[str]:
        return [q.strip()[:300] for q in value if q.strip()]


class AuditBody(BaseModel):
    url: str = Field(min_length=4, max_length=300)
    max_pages: int = Field(25, ge=1, le=100)


class TrendsBody(BaseModel):
    keywords: list[str] = Field(min_length=1, max_length=5)
    state: str | None = Field(None, max_length=60, pattern=_PLACE)
    city: str | None = Field(None, max_length=60, pattern=_PLACE)  # shown as its state broken down by city
    timeframe: Literal["day", "week", "month", "quarter", "year", "5years"] = "year"

    @field_validator("keywords")
    @classmethod
    def _clean(cls, value: list[str]) -> list[str]:
        value = [k.strip()[:80] for k in value if k.strip()]
        if not value:
            raise ValueError("give at least one keyword")
        return value


class ManualAnswersBody(BaseModel):
    """Answers pasted by hand for one open query. An empty list removes them."""
    source_url: str = Field(min_length=1, max_length=2000, pattern=_HTTP_URL)
    question: str = Field(min_length=1, max_length=300)
    answers: list[str] = Field(default_factory=list, max_length=MAX_ANSWERS_PER_QUESTION)

    @field_validator("answers")
    @classmethod
    def _clean_answers(cls, value: list[str]) -> list[str]:
        if any(len(a) > MAX_ANSWER_CHARS for a in value):
            raise ValueError(f"each answer can be at most {MAX_ANSWER_CHARS} characters")
        return [a for a in value if a.strip()]


_PERSON = Field(min_length=2, max_length=80, pattern=r"^[^\x00-\x1f<>]+$")


class ReplyAddBody(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    platform: Literal["google", "reddit", "quora", "youtube", "instagram", "facebook"]
    record_type: str = Field("question", max_length=40)
    source_url: str = Field(min_length=1, max_length=2000, pattern=_HTTP_URL)
    graph_id: str | None = Field(None, max_length=64, pattern=r"^[0-9_]+$")
    context: list[str] = Field(default_factory=list, max_length=10)
    reply: str | None = Field(None, max_length=3000)  # start from a written answer (disclosure line added)


class OpenAnswerItem(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    source_url: str = Field(min_length=1, max_length=2000, pattern=_HTTP_URL)
    platform: str = Field(max_length=20)
    context: list[str] = Field(default_factory=list, max_length=5)


class OpenAnswersBody(BaseModel):
    items: list[OpenAnswerItem] = Field(min_length=1, max_length=30)
    generate: bool = False  # False: only return cached answers (no Claude call)
    refresh: bool = False  # True: rewrite even the cached ones


class ReplyEditBody(BaseModel):
    reply: str = Field(max_length=3000)


# Signed in, the account's name is recorded and these are ignored; they only matter with login turned off (tests).
_OPTIONAL_PERSON = Field(None, min_length=2, max_length=80, pattern=r"^[^\x00-\x1f<>]+$")


class ReplyApproveBody(BaseModel):
    approver: str | None = _OPTIONAL_PERSON


class ReplyPostBody(BaseModel):
    by: str | None = _OPTIONAL_PERSON
    confirm: Literal[True]  # explicit: the client must say it means to publish


class ReplyMarkPostedBody(BaseModel):
    by: str | None = _OPTIONAL_PERSON
    url: str | None = Field(None, max_length=2000, pattern=_HTTP_URL)


class LoginBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD)


class ProfileBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)


class PasswordChangeBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=MAX_PASSWORD)
    new_password: str = Field(min_length=1, max_length=MAX_PASSWORD)


_ID_LIST = Field(default_factory=list, max_length=50)


class UserCreateBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD)
    roles: list[int | str] = Field(default_factory=lambda: ["marketer"], max_length=20)
    projects: list[str] = Field(default_factory=lambda: [ALL_PROJECTS], max_length=50)


class UserUpdateBody(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=80)
    roles: list[int | str] | None = Field(None, max_length=20)
    projects: list[str] | None = Field(None, max_length=50)
    active: bool | None = None


class RoleBody(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str = Field("", max_length=500)
    type: str | None = Field(None, max_length=30)
    status: bool = True


class RoleUpdateBody(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=100)
    description: str | None = Field(None, max_length=500)
    type: str | None = Field("__keep__", max_length=30)
    status: bool | None = None


class RolePermissionsBody(BaseModel):
    page_action_ids: list[int] = Field(default_factory=list, max_length=500)


class ImageBody(BaseModel):
    image: str = Field(min_length=30, max_length=7_200_000)  # data URL; 5 MB of image is ~6.7 MB as base64


class ProjectBody(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=60)
    brand_name: str | None = Field(None, max_length=80)
    website: str | None = Field(None, max_length=200)
    own_brand_terms: list[str] | str | None = None
    competitor_terms: list[str] | str | None = None
    color: str | None = Field(None, max_length=20)
    specialty: str | None = Field(None, max_length=80)
    specialist: str | None = Field(None, max_length=60)
    sample_keywords: list[str] | str | None = None
    clinic_facts: str | None = Field(None, max_length=6000)  # address, phones, hours, doctors for content
    meta_page_access_token: str | None = Field(None, max_length=600)


class PasswordResetBody(BaseModel):
    password: str = Field(min_length=1, max_length=MAX_PASSWORD)


class AiQuestionsBody(BaseModel):
    keyword: str = Field(min_length=1, max_length=100)
    country: str = Field("in", pattern=r"^[A-Za-z]{2}$")
    region: str | None = Field(None, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9 .,&'()/-]*$")


class KeywordExportBody(BaseModel):
    results: list[dict] = Field(min_length=1, max_length=4)
    name: str = Field("keywords", max_length=100)


class ExportBody(BaseModel):
    plan: dict
    keywords: list[dict] = Field(default_factory=list, max_length=5000)
    clusters: list[dict] = Field(default_factory=list, max_length=500)


class TokenBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class TokenRevokeBody(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{12}$")


MCP_INSTRUCTIONS = (
    "SEO Connect is a healthcare marketing team's research and planning tool, organised in projects (one per "
    "brand, e.g. Indira IVF, Abha Surgy). Start with list_projects and pass `project` to every other tool.\n"
    "Read tools: saved blog plans, campaign plans, keyword research runs, social listening runs and content "
    "calendars, plus live Google Trends and what is trending now.\n"
    "Write tools, for a full monthly content calendar without the app's paid AI: "
    "(1) run_keyword_research to see what people search; (2) create_calendar builds the month (Instagram, YouTube, "
    "blog, Facebook, Google Business Profile) from keyword research with a TOFU / MOFU / BOFU mix and returns the "
    "posts plus a writing guide (brand, clinic facts, NMC rules, per-format and per-funnel instructions); "
    "(3) YOU write each post (hook, script or outline or slides, on-screen text, caption, hashtags, CTA, "
    "language, notes) following that guide and save them with save_calendar_posts, up to 20 at a time, until "
    "to_write is 0; (4) get_calendar_export_link gives the Excel (Read Me, Calendar, Month View, Summary, Search "
    "Insights). A post with an NMC claim pattern is refused with the reason: rewrite it and send it again. "
    "All content must follow the NMC advertising rules (no superlatives, success rates, guarantees, "
    "testimonials, offers or fear) and a person signs off before anything is posted.")


def create_app(settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None,
               allowed_hosts: list[str] | None = None, store_dir: Path | None = None,
               manual_answers_file: Path | None = None, replies_file: Path | None = None,
               ai_answers_file: Path | None = None, youtube_account_file: Path | None = None,
               google_transport: httpx.BaseTransport | None = None, users_file: Path | None = None,
               audits_dir: Path | None = None, audit_resolve=None, db: database.Database | None = None,
               roles_file: Path | None = None, projects_file: Path | None = None,
               require_login: bool = True) -> FastAPI:
    app = FastAPI(title="SEO Connect", docs_url=None, redoc_url=None, openapi_url=None)
    hosts = allowed_hosts or ["127.0.0.1", "localhost", "[::1]", "testserver"]
    # Blocks DNS-rebinding: a malicious site can't drive this server through the browser.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    searches = asyncio.Semaphore(2)  # protects API quotas from a burst of clicks
    jobs = Jobs()  # long actions run in the background: no proxy timeouts, and Cancel stops the server work

    async def respond(request: Request, kind: str, work) -> Any:
        """Run `work` now (plain request) or as a background job (?job=1: 202 + job id to poll)."""
        if request.query_params.get("job") != "1":
            return await work
        user = getattr(request.state, "user", None)
        try:
            view = jobs.start(work, kind=kind, owner=(user or {}).get("id") or "", project=P())
        except JobError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return JSONResponse(view, status_code=202)

    def job_owner(request: Request) -> str:
        return (getattr(request.state, "user", None) or {}).get("id") or ""

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, request: Request) -> Response:
        try:
            return JSONResponse(jsonable_encoder(jobs.get(job_id, job_owner(request))))
        except JobError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.delete("/api/jobs/{job_id}")
    async def cancel_job(job_id: str, request: Request) -> dict:
        try:
            return jobs.cancel(job_id, job_owner(request))
        except JobError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    # PostgreSQL when connected (DB_HOST in .env), otherwise JSON files; no file (tests) = in memory only.
    table = db.table if db is not None else (lambda name: None)
    store = SearchStore(store_dir, table=table("searches"))
    manual = ManualAnswers(manual_answers_file, table=table("manual_answers"))
    projects = ProjectStore(projects_file, table=table("projects"))
    store.default_project = projects.default_id  # searches are capped per project
    roles = RbacStore(db if getattr(db, "supports_sql", False) else None,
                      path=roles_file if not getattr(db, "supports_sql", False) else None)  # actions, pages, page_actions, roles, role_permissions, user_roles (like the marketing agent)
    images = S3Storage(settings)
    youtube_accounts: dict[str, YouTubeAccount] = {}

    def youtube_for(project_id: str) -> YouTubeAccount:
        """Each project connects its own channel; the default project keeps the original storage key."""
        if project_id not in youtube_accounts:
            is_default = project_id == projects.default_id
            path = None
            if youtube_account_file:
                path = youtube_account_file if is_default else youtube_account_file.with_name(f"youtube_account.{project_id}.json")
            youtube_accounts[project_id] = YouTubeAccount(path, table=table("settings"),
                                                          key="youtube_account" if is_default else f"youtube_account:{project_id}")
        return youtube_accounts[project_id]

    ga_accounts: dict[str, ga.AnalyticsAccount] = {}
    ga_reports = ga.ReportCache()

    def analytics_for(project_id: str) -> ga.AnalyticsAccount:
        """Each project connects its own Google Analytics sign-in and property."""
        if project_id not in ga_accounts:
            path = youtube_account_file.with_name(f"ga_account.{project_id}.json") if youtube_account_file else None
            ga_accounts[project_id] = ga.AnalyticsAccount(path, table=table("settings"), key=f"ga_account:{project_id}")
        return ga_accounts[project_id]

    def settings_for(project_id: str | None) -> Settings:
        project = projects.find(project_id) or projects.find(projects.default_id)
        if project is None:
            return settings
        return project_settings(settings, project, youtube_for(project["id"]).refresh_token)

    def S() -> Settings:  # noqa: N802 - the current request's settings (its project's brand and accounts)
        return CURRENT_SETTINGS.get() or settings

    def P() -> str:  # noqa: N802 - the current request's project id
        return CURRENT_PROJECT.get() or projects.default_id

    def in_project(item: dict | None) -> bool:
        """Saved before projects existed = belongs to the default project."""
        if os.getenv("SEO_CONNECT_DUMMY_DATA") == "1":  # --dummy-data: every project shows the demo data
            return item is not None
        return item is not None and (item.get("project_id") or projects.default_id) == P()

    replies = ReplyQueue(settings, replies_file, table=table("replies"), settings_for=settings_for)
    ai_answers = AiAnswers(ai_answers_file, table=table("ai_answers"))
    sign_ins = PendingSignIns()
    writing = asyncio.Semaphore(1)  # one batch of Claude answers at a time
    blog_writers = asyncio.Semaphore(2)  # full blog articles: two at a time per server
    users = UserStore(users_file, table=table("users"), rbac=roles)
    sessions = Sessions()
    throttle = LoginThrottle()
    setup_lock = asyncio.Lock()

    def current_user(request: Request) -> dict | None:
        user = users.find(sessions.user_id(request.cookies.get(SESSION_COOKIE)))
        return user if user and user["active"] else None

    def actor(request: Request, typed: str | None) -> str:
        """Who to record on a reply: the signed-in account, else (login off) the typed name."""
        user = getattr(request.state, "user", None)
        name = user["name"] if user else (typed or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="Name the person approving or posting.")
        return name

    def acting(request: Request) -> dict:
        """The signed-in account (with login off, a stand-in that may do everything)."""
        user = getattr(request.state, "user", None)
        return user or {"id": "", "email": None, "roles": sorted(roles.super_admin_ids), "is_super_admin": True,
                        "projects": [ALL_PROJECTS]}

    def perms_of(user: dict | None) -> set[str]:
        return roles.permissions(user.get("roles", [])) if user else set()

    def accessible_projects(user: dict | None) -> list[dict]:
        if not require_login or user is None:
            return projects.list()
        return [p for p in projects.list() if can_open(user, p["id"])]

    def check_grants(request: Request, role_refs: list, project_ids: list[str]) -> None:
        """Nobody can hand out more than they have: unknown roles/projects, Super Admin or extra permissions."""
        me = acting(request)
        try:
            role_ids = roles.resolve(role_refs)
        except RoleError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        bad = [p for p in project_ids if p != ALL_PROJECTS and not projects.find(p)]
        if bad:
            raise HTTPException(status_code=400, detail=f"Unknown project(s): {', '.join(bad)}")
        # projects: nobody (Super Admin included) can hand out a project they can't open themselves
        if ALL_PROJECTS in project_ids and ALL_PROJECTS not in me.get("projects", []):
            raise HTTPException(status_code=403, detail="You can only give access to projects you can open yourself.")
        if any(not can_open(me, p) for p in project_ids if p != ALL_PROJECTS):
            raise HTTPException(status_code=403, detail="You can only give access to projects you can open yourself.")
        if is_super_admin(me):
            return
        if roles.is_super_admin(role_ids):
            raise HTTPException(status_code=403, detail="Only a Super Admin can give the Super Admin role.")
        extra = roles.permissions(role_ids) - perms_of(me)
        if extra:
            raise HTTPException(status_code=403, detail="You can't give a role with permissions you don't have yourself.")
        if ALL_PROJECTS in project_ids and ALL_PROJECTS not in me.get("projects", []):
            raise HTTPException(status_code=403, detail="You can only give access to projects you can open yourself.")
        if any(not can_open(me, p) for p in project_ids if p != ALL_PROJECTS):
            raise HTTPException(status_code=403, detail="You can only give access to projects you can open yourself.")

    @app.middleware("http")
    async def same_origin_writes(request: Request, call_next):
        """Another website open in the browser must never be able to post replies through this server."""
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin:
                origin_host = (urlsplit(origin).hostname or "").lower()
                own_host = (urlsplit(f"//{request.headers.get('host', '')}").hostname or "").lower()
                # Same site (incl. the public name behind nginx) or a listed host; "*" never counts here.
                trusted = {h.strip("[]").lower() for h in hosts if h != "*"} | {own_host}
                if origin_host not in trusted:
                    return JSONResponse({"detail": "Cross-origin request refused."}, status_code=403)
        return await call_next(request)

    def scope() -> str:
        """Answer-store scope of the current project ("" = the default project, see manual_answers.scoped)."""
        return "" if P() == projects.default_id else P()

    def with_manual_answers(payload: dict) -> dict:
        for q in payload.get("insights", {}).get("open_queries", []):
            key = scoped(scope(), q.get("answer_key", ""))
            q["manual_answers"] = manual.get(key)
            q["ai_answer"] = ai_answers.get(key)
        return payload

    @app.middleware("http")
    async def signed_in(request: Request, call_next):
        """Every API call needs a signed-in, active account (runs before the same-origin check)."""
        request.state.user = user = current_user(request)
        path = request.url.path
        if require_login and path.startswith("/api/") and path not in _PUBLIC_API and not user:
            return JSONResponse({"detail": "Sign in to continue."}, status_code=401)
        # Project: the switcher sends X-Project (browser navigations use ?project=); otherwise the first allowed one.
        wanted = request.headers.get("x-project") or request.query_params.get("project") or ""
        allowed = [p["id"] for p in accessible_projects(user)] if user or not require_login else []
        if wanted and projects.find(wanted) and (not require_login or (user and can_open(user, wanted))):
            project_id = wanted
        elif wanted and user and projects.find(wanted) and path.startswith("/api/") and path not in _PUBLIC_API:
            return JSONResponse({"detail": "You don't have access to this project."}, status_code=403)
        else:
            project_id = projects.default_id if projects.default_id in allowed or not allowed else allowed[0]
        if require_login and user and not allowed and path.startswith("/api/") and \
                rbac.required(request.method, path) != set() and path not in _PUBLIC_API:
            return JSONResponse({"detail": "You haven't been given access to any project yet. Ask an admin."},
                                status_code=403)
        # Permission for this route (roles & permissions, same model as the marketing agent)
        if require_login and user and path.startswith("/api/") and path not in _PUBLIC_API:
            need = rbac.required(request.method, path)
            if need is None:
                return JSONResponse({"detail": "This action has no permission rule."}, status_code=403)
            if need and not (need & perms_of(user)):
                return JSONResponse({"detail": "You don't have permission to do this. Ask an admin to update your role."},
                                    status_code=403)
        request.state.project = project_id
        project_token = CURRENT_PROJECT.set(project_id)
        settings_token = CURRENT_SETTINGS.set(settings_for(project_id))
        try:
            return await call_next(request)
        finally:
            CURRENT_PROJECT.reset(project_token)
            CURRENT_SETTINGS.reset(settings_token)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response: Response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if images.configured:  # profile photos and project images are served from S3
            response.headers["Content-Security-Policy"] = SECURITY_HEADERS["Content-Security-Policy"].replace(
                "img-src 'self' data:", f"img-src 'self' data: {images.public_base}")
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            # Revalidate on every load (cheap 304 via ETag) so an update never runs against stale JS.
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(UI_DIR / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:  # browsers ask for this path on their own
        return FileResponse(UI_DIR / "brand" / "favicon.png", media_type="image/png")

    @app.get("/api/platforms")
    async def platforms() -> dict:
        availability = Aggregator(S(), transport=transport).availability()
        return {
            "platforms": [{"name": name, "available": ok, "reason": reason}
                          for name, (ok, reason) in availability.items()],
            "defaults": {"limit": S().default_limit, "comments": S().default_comments,
                         "country": S().search_country, "language": S().search_language},
            "serp_configured": bool(S().serp_provider),
            "content_writer": bool(S().anthropic_api_key),
            "brand_name": S().brand_name,
            "dummy_data": os.getenv("SEO_CONNECT_DUMMY_DATA") == "1",
            "reply_posting": capabilities(S()),
            "campaign_channels": {k: v["label"] for k, v in CAMPAIGN_CHANNELS.items()},
        }

    @app.post("/api/keywords")
    async def keywords(body: KeywordBody) -> dict:
        request = KeywordRequest(keyword=body.keyword, source=body.source, country=body.country.lower(),
                                 language=body.language.lower(), include_serp=body.include_serp, region=body.region)
        async with searches:
            try:
                result = await KeywordEngine(S(), transport=transport).run(request)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except FetchError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        search_id = store.save({**result, "project_id": P()})
        return store.get(search_id) or result

    @app.get("/api/searches")
    async def list_searches() -> dict:
        return {"searches": [s for s in store.list() if in_project(s)]}

    @app.get("/api/searches/{search_id}")
    async def get_search(search_id: str) -> dict:
        found = store.get(search_id)
        found = found if in_project(found) else None
        if not found:
            raise HTTPException(status_code=404, detail="search not found")
        return found

    @app.delete("/api/searches/{search_id}", status_code=204)
    async def delete_search(search_id: str) -> Response:
        if not in_project(store.get(search_id)) or not store.delete(search_id):
            raise HTTPException(status_code=404, detail="search not found")
        return Response(status_code=204)

    calendars = CalendarStore(table("calendars"), folder=(audits_dir.parent / "calendars") if audits_dir else None)
    calendar_locks: dict[str, asyncio.Lock] = {}

    async def make_calendar(settings_: Settings, project_id: str, by: str | None, *, keyword: str, month: str,
                            cadence: dict[str, int], region: str | None, country: str, language: str,
                            include_serp: bool = False, funnel_mix: dict | None = None) -> dict:
        """Google (+ YouTube) research, both saved as research runs, then the calendar, saved. No Claude call."""
        base = dict(country=country.lower(), language=language.lower())
        engine = KeywordEngine(settings_, transport=transport)
        async with searches:
            google = await engine.run(KeywordRequest(keyword=keyword, include_serp=include_serp, region=region, **base))
            youtube = None
            if cadence.get("youtube") or cadence.get("instagram"):
                try:
                    youtube = await engine.run(KeywordRequest(keyword=keyword, source="youtube", **base))
                except FetchError:
                    youtube = None  # the calendar still works from Google ideas alone
        google["id"] = store.save({**google, "project_id": project_id, "origin": "calendar"})
        if youtube:
            youtube["id"] = store.save({**youtube, "project_id": project_id, "origin": "calendar"})
        calendar_plan = build_calendar(month, google["keyword"], google, youtube, cadence, region,
                                       country=country, funnel_mix=funnel_mix)
        calendar = new_calendar(calendar_plan, google, youtube, project_id=project_id, by=by,
                                country=country.lower(), language=language.lower())
        await asyncio.to_thread(calendars.save, calendar)
        return {"research": google, "youtube": youtube, "plan": calendar["plan"], "calendar": calendar}

    @app.get("/api/calendars")
    async def list_calendars() -> dict:
        return {"items": await asyncio.to_thread(calendars.list, P(), projects.default_id)}

    def own_calendar(calendar_id: str) -> dict:
        found = calendars.get(calendar_id)
        if not in_project(found):
            raise HTTPException(status_code=404, detail="calendar not found")
        return found

    @app.get("/api/calendars/{calendar_id}")
    async def get_calendar(calendar_id: str) -> dict:
        return await asyncio.to_thread(own_calendar, calendar_id)

    @app.get("/api/calendars/{calendar_id}/xlsx")
    async def calendar_xlsx(calendar_id: str) -> Response:
        cal = await asyncio.to_thread(own_calendar, calendar_id)
        content = plan_to_xlsx(cal["plan"], cal.get("keywords") or [], cal.get("clusters") or [])
        name = re.sub(r"[^a-z0-9]+", "-", str(cal.get("seed") or "plan").lower()).strip("-") or "plan"
        month = re.sub(r"[^0-9-]", "", str(cal.get("month") or ""))
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="content-calendar-{name}-{month}.xlsx"'})

    @app.patch("/api/calendars/{calendar_id}/items/{item_id}")
    async def patch_calendar_item(calendar_id: str, item_id: str, body: CalendarItemPatch, request: Request) -> dict:
        """Save one post's edit: reschedule, title, status, owner, or a generated brief / blog article."""
        user = getattr(request.state, "user", None)
        async with calendar_locks.setdefault(calendar_id, asyncio.Lock()):  # one writer per calendar
            cal = await asyncio.to_thread(own_calendar, calendar_id)
            try:
                item = update_item(cal, item_id, body.model_dump(exclude_unset=True), by=user["name"] if user else None)
            except LookupError as exc:
                raise HTTPException(status_code=404, detail="Post not found in this calendar.") from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            await asyncio.to_thread(calendars.save, cal)
        return {"item": item, **progress(cal)}

    @app.delete("/api/calendars/{calendar_id}", status_code=204)
    async def delete_calendar(calendar_id: str) -> Response:
        await asyncio.to_thread(own_calendar, calendar_id)
        await asyncio.to_thread(calendars.delete, calendar_id)
        return Response(status_code=204)

    @app.post("/api/plan")
    async def plan(body: PlanBody, request: Request) -> dict:
        """Google research (with region) + YouTube research, then a channel-wise monthly calendar, saved."""
        user = getattr(request.state, "user", None)
        try:
            made = await make_calendar(S(), P(), user["name"] if user else None, keyword=body.keyword, month=body.month,
                                       cadence=body.cadence, region=body.region, country=body.country,
                                       language=body.language, include_serp=body.include_serp,
                                       funnel_mix=body.funnel_mix)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FetchError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"research": made["research"], "youtube": made["youtube"], "plan": made["plan"],
                "calendar_id": made["calendar"]["id"]}

    @app.post("/api/brief")
    async def brief(body: ScriptBody) -> dict:
        """Deliverable brief (objective, hooks, outline, must-include, visual direction, NMC checklist) for one card."""
        item = body.item.model_dump()
        if item.get("event"):
            ev = item["event"]
            item["event"] = {k: str(ev.get(k, ""))[:200] for k in ("date", "name", "kind", "rule")}
        try:
            return await generate_content(S(), item, month=body.month, region=body.region,
                                          country=body.country, language=body.language)
        except ScriptGenError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/keywords/xlsx")
    async def keywords_xlsx(body: KeywordExportBody) -> Response:
        """Keyword research in AnswerSocrates' column layout (Type, Modifier, Question, Keyword Label, ...)."""
        if sum(len(r.get("keywords", [])) for r in body.results) > 20000:
            raise HTTPException(status_code=400, detail="too many keywords")
        content = keywords_to_answersocrates_xlsx(body.results)
        name = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "keywords"
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})

    def _territory(body: TerritoryBody):
        try:
            return territory_from(body.model_dump())
        except TerritoryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/ai-questions")
    async def ai_questions(body: AiQuestionsBody) -> dict:
        """Questions people typically ask AI assistants about the keyword (estimated by Claude)."""
        try:
            return await ai_assistant_questions(S(), body.keyword, body.country.lower(), body.region)
        except ScriptGenError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/trends")
    async def trends(body: TrendsBody) -> dict:
        """Google Trends: relative interest over time, related searches and interest by region."""
        try:
            if os.getenv("SEO_CONNECT_DUMMY_DATA") == "1":  # --dummy-data: local demo, no Google call
                return dummy_trends(body.keywords, body.state, body.timeframe, body.city if body.state else None)
            return await google_trends(body.keywords, body.state, body.timeframe, serpapi_key=S().serpapi_api_key,
                                       city=body.city if body.state else None)
        except TrendsError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/trending")
    async def trending(geo: str = "IN") -> dict:
        """What is trending right now on any topic: Google searches, YouTube most popular, Reddit hot."""
        if os.getenv("SEO_CONNECT_DUMMY_DATA") == "1":
            return dummy_trending(geo)
        return await trending_now(S(), geo, transport=transport)

    # ------------------------------------------------------------ site audit (SEO, GEO, AEO)

    audit_table = table("audits")
    audits: dict[str, dict] = {}  # file / memory mode only
    if audit_table is None and audits_dir and audits_dir.is_dir():
        for f in audits_dir.glob("*.json"):
            try:
                audits[f.stem] = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
    auditing = asyncio.Semaphore(2)  # two crawls at a time, the rest queue: polite to sites and to this server

    def audit_summary(audit_id: str, a: dict) -> dict:
        return {"id": audit_id, "site": a["site"], "audited_at": a["audited_at"], "pages_crawled": a["pages_crawled"],
                "scores": {k: v["score"] for k, v in a["scores"].items()}, "by": a.get("by"),
                "project_id": a.get("project_id")}

    def audit_get(audit_id: str) -> dict | None:
        if not re.fullmatch(r"[0-9a-f]{12}", audit_id):
            return None
        audit = audit_table.get(audit_id) if audit_table is not None else audits.get(audit_id)
        return audit if in_project(audit) else None

    @app.post("/api/audit")
    async def run_audit(body: AuditBody, request: Request) -> Any:
        return await respond(request, "audit", audit_work(body, request))

    async def audit_work(body: AuditBody, request: Request) -> dict:
        async with auditing:  # waits its turn (the page shows it as running) instead of refusing
            try:
                kwargs = {"transport": transport, "pagespeed_key": S().pagespeed_api_key}
                if audit_resolve:
                    kwargs["resolve"] = audit_resolve
                result = await audit_site(body.url, body.max_pages, **kwargs)
            except AuditError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        user = getattr(request.state, "user", None)
        result["by"] = user["name"] if user else None
        result["project_id"] = P()
        audit_id = uuid.uuid4().hex[:12]
        result["id"] = audit_id
        if audit_table is not None:
            await asyncio.to_thread(audit_table.put, audit_id, result, audit_summary(audit_id, result))
        else:
            audits[audit_id] = result
            if audits_dir:
                audits_dir.mkdir(parents=True, exist_ok=True)
                (audits_dir / f"{audit_id}.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return result

    @app.get("/api/audits")
    async def list_audits() -> dict:
        if audit_table is not None:
            return {"items": [m for _, m in await asyncio.to_thread(audit_table.list_meta, 500) if m and in_project(m)][:50]}
        items = sorted((audit_summary(k, a) for k, a in audits.items() if in_project(a)), key=lambda a: -a["audited_at"])
        return {"items": items[:50]}

    @app.get("/api/audits/{audit_id}")
    async def get_audit(audit_id: str) -> dict:
        audit = await asyncio.to_thread(audit_get, audit_id)
        if audit is None:
            raise HTTPException(status_code=404, detail="Audit not found.")
        return audit

    @app.delete("/api/audits/{audit_id}", status_code=204)
    async def delete_audit(audit_id: str) -> Response:
        if not re.fullmatch(r"[0-9a-f]{12}", audit_id):
            raise HTTPException(status_code=404, detail="Audit not found.")
        if await asyncio.to_thread(audit_get, audit_id) is None:
            raise HTTPException(status_code=404, detail="Audit not found.")
        if audit_table is not None:
            if not await asyncio.to_thread(audit_table.delete, audit_id):
                raise HTTPException(status_code=404, detail="Audit not found.")
            return Response(status_code=204)
        if audits.pop(audit_id, None) is None:
            raise HTTPException(status_code=404, detail="Audit not found.")
        if audits_dir:
            (audits_dir / f"{audit_id}.json").unlink(missing_ok=True)
        return Response(status_code=204)

    @app.post("/api/regional")
    async def regional(body: RegionalBody, request: Request) -> Any:
        return await respond(request, "regional", regional_work(body))

    async def regional_work(body: RegionalBody) -> dict:
        """Live web research on a territory for one month (Claude + web search), cached 14 days."""
        territory = _territory(body.territory)
        try:
            return await regional_brief(S(), territory, body.month, tuple(body.channels), refresh=body.refresh)
        except ScriptGenError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # ------------------------------------------------------------ blog planner (TOFU / MOFU / BOFU, saved per project)

    blog_plans = BlogPlanStore(table("blog_plans"), folder=(audits_dir.parent / "blog_plans") if audits_dir else None)
    planning_now: dict[str, dict] = {}  # project id -> who started the plan being researched, and when

    @contextlib.asynccontextmanager
    async def planning_slot(project_id: str, who: str | None):
        """One plan at a time per project (research is heavy); other projects plan in parallel."""
        planning_now[project_id] = {"by": who or "someone", "since": time.time()}
        try:
            yield
        finally:
            planning_now.pop(project_id, None)

    def blog_plan_or_404(plan_id: str) -> dict:
        plan = blog_plans.get(plan_id)
        if plan is None or (plan.get("project_id") or projects.default_id) != P():
            raise HTTPException(status_code=404, detail="Blog plan not found.")
        return plan

    @app.get("/api/blog-plans")
    async def list_blog_plans() -> dict:
        return {"items": await asyncio.to_thread(blog_plans.list, P(), projects.default_id)}

    @app.get("/api/blog-plans/{plan_id}")
    async def get_blog_plan(plan_id: str) -> dict:
        return await asyncio.to_thread(blog_plan_or_404, plan_id)

    @app.post("/api/blog-plans")
    async def create_blog_plan(body: BlogPlanBody, request: Request) -> Any:
        if not S().anthropic_api_key and os.getenv("SEO_CONNECT_DUMMY_DATA") != "1":
            raise HTTPException(status_code=503, detail="Set ANTHROPIC_API_KEY in .env to plan blog topics.")
        return await respond(request, "blog-plan", blog_plan_work(body, request))

    async def blog_plan_work(body: BlogPlanBody, request: Request) -> dict:
        """Real searches for the project's keywords -> Claude topics per funnel stage -> no repeats -> saved plan."""
        busy = planning_now.get(P())
        if busy:
            mins = max(1, round((time.time() - busy["since"]) / 60))
            raise HTTPException(status_code=429, detail=(
                f"{busy['by']} started a blog plan for this project {mins} minute{'s' if mins != 1 else ''} ago and it's "
                "still researching (usually 3-6 minutes). Try again when it's done; it will appear under Saved blog plans."))
        project = projects.find(P()) or {}
        seeds = body.seeds or (project.get("sample_keywords") or [])[:3] or [S().specialty.split()[0].lower()]
        user = getattr(request.state, "user", None)
        async with planning_slot(P(), user["name"] if user else None):
            demand: list[dict] = []
            seen: set[str] = set()
            for seed in seeds[:3]:
                async with searches:
                    try:
                        found = await KeywordEngine(S(), transport=transport).run(KeywordRequest(
                            keyword=seed, source="google", country="in", language="en", region=body.place))
                    except (ValueError, FetchError):
                        continue
                for k in found.get("keywords", []):
                    kw = clean_keyword(k["keyword"])
                    if kw in seen or is_foreign(kw):
                        continue
                    seen.add(kw)
                    demand.append({"search": kw, "intent": k.get("intent"), "funnel": k.get("funnel")})
            studio = 0
            team_rows: list[dict] = [k.model_dump() for k in body.keywords]  # the team's own keyword runs
            for sid in body.search_ids:  # saved Keyword research searches of this project, read here (1,000+ ideas)
                saved = await asyncio.to_thread(store.get, sid)
                if saved and in_project(saved):
                    team_rows += sorted(saved.get("keywords") or [], key=lambda k: k.get("position", 99))[:400]
            for k in team_rows:
                kw = clean_keyword(k.get("keyword") or "")
                if not kw or kw in seen or is_foreign(kw) or k.get("brand") == "competitor":
                    continue
                seen.add(kw)
                studio += 1
                demand.append({"search": kw, "intent": k.get("intent"), "group": k.get("group"), "from": "keyword research"})
            where = resolve_place(body.place) if body.place else {"city": None, "state": None}

            async def trends_step():
                if not body.use_trends:
                    return [], "turned off"
                pool = [{"keyword": d["search"], "group": d.get("group") or "", "position": i} for i, d in enumerate(demand)]
                result, error = await campaign_trends(pool, where["state"], seeds[0], transport=transport,
                                                      serpapi_key=S().serpapi_api_key)
                return compact_trends(result), error

            async def social_step():
                """A fresh social listening run (the latest posts, last month) for the main keyword in the place."""
                query = f"{seeds[0]} {body.place}".strip() if body.place else seeds[0]
                geo = ",".join(p for p in (where.get("city"), where.get("state"), "India") if p) if where.get("state") else None
                try:
                    async with searches:
                        run = await asyncio.wait_for(Aggregator(S(), transport=transport).run(SearchRequest(
                            query=query, limit=10, comments_per_item=5, geo_location=geo, time_range="month"),
                            ALL_PLATFORMS), timeout=300)
                except Exception:  # noqa: BLE001 - research is best effort; the plan still uses the rest
                    return {}
                ins = run.get("insights", {})
                return {"run": query, "run_at": run.get("generated_at", ""),
                        "open_questions": [q["question"] for q in ins.get("open_queries", [])
                                           if q.get("question") and on_topic(q["question"], project)][:40],
                        "pain_points": [text for text in (" ".join(x for x in (p.get("title"), p.get("content_snippet")) if x)[:300]
                                                          for p in ins.get("pain_points", [])) if on_topic(text[:70], project)][:15],
                        "trending_topics": [t["term"] for t in ins.get("trending_topics", []) if t.get("term")][:20],
                        "results": run.get("total_results", 0)}

            async def market_step():
                """Web market research on the place for the month (events, language, culture, health context)."""
                try:
                    district = where.get("city") if where.get("city") else None
                    territory = territory_from({"state": where.get("state"), "district": district}) if where.get("state") \
                        else territory_from({})
                except TerritoryError:
                    territory = territory_from({"state": where.get("state")}) if where.get("state") else territory_from({})
                try:
                    return await regional_brief(S(), territory, body.month, ("blog",))
                except ScriptGenError:
                    return {}

            (trend_rows, trends_error), fresh_social, market = await asyncio.gather(trends_step(), social_step(), market_step())
            social = fresh_social
            team_runs = [body.social.model_dump()] if body.social else []
            for rid in body.social_run_ids:  # saved Social listening runs of this project
                run = await asyncio.to_thread(social_runs.get, rid)
                if run and in_project(run):
                    team_runs.append(run)
            for one in team_runs:  # the team's own runs add their questions on top of the fresh one
                saved = compact_social(one)
                for key in ("open_questions", "pain_points", "trending_topics"):
                    social.setdefault(key, [])
                    extra = [x for x in saved.get(key, []) if key == "trending_topics" or on_topic(str(x)[:70], project)]
                    social[key] = list(dict.fromkeys([*social[key], *extra]))
                social.setdefault("run", saved.get("run"))
            market_brief = (market or {}).get("brief") or {}
            market_for_planner = {k: market_brief.get(k) for k in ("territory_summary", "languages", "events", "seasonal_context",
                                  "cultural_nuances", "audience_insights", "local_search_terms", "sensitivities")} if market_brief else {}
            existing = await asyncio.to_thread(blog_plans.existing_topics, P(), projects.default_id)
            try:
                candidates = await plan_topics(S(), month=body.month, place=body.place or "", count=body.count,
                                               mix=body.mix, searches=demand, existing=existing,
                                               trends=trend_rows, social=social, market=market_for_planner,
                                               languages=body.languages)
            except ScriptGenError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        topics = pick_topics(candidates, existing, body.count, body.mix)
        if not topics:
            raise HTTPException(status_code=409, detail="Every suggested topic repeats one already planned. Try another place or month.")
        user = getattr(request.state, "user", None)
        sources = {"searches": len(demand) - studio, "keyword_research": studio,
                   "trends": len(trend_rows), "trends_note": "" if trend_rows else (trends_error or "no data"),
                   "social_run": social.get("run") or "", "social_questions": len(social.get("open_questions") or []),
                   "social_pain_points": len(social.get("pain_points") or []),
                   "market": bool(market_brief), "market_events": len(market_brief.get("events") or [])}
        research = {"searches": demand[:120], "trends": trend_rows, "social": social,
                    "market": {"brief": market_brief, "sources": (market or {}).get("sources", [])[:15]} if market_brief else {}}
        plan = new_plan(project_id=P(), month=body.month, place=body.place or "", mix=body.mix, topics=topics,
                        by=user["name"] if user else None, searches_used=len(demand), sources=sources,
                        languages=body.languages, research=research)
        return await asyncio.to_thread(blog_plans.save, plan)

    @app.get("/api/blog-plans/{plan_id}/excel")
    async def blog_plan_excel(plan_id: str) -> Response:
        """The publishing-portal workbook with the calendar pre-filled, for Claude to complete with the skill."""
        plan = await asyncio.to_thread(blog_plan_or_404, plan_id)
        project = projects.find(plan.get("project_id") or projects.default_id) or {}
        data = await asyncio.to_thread(excel_template, plan, project)
        return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{skill_name(plan, project)}-blogs.xlsx"'})

    @app.get("/api/blog-plans/{plan_id}/skill")
    async def blog_plan_skill(plan_id: str) -> Response:
        """The plan as a Claude skill file: research, 30-day funnel calendar, human-voice and NMC writing rules."""
        plan = await asyncio.to_thread(blog_plan_or_404, plan_id)
        project = projects.find(plan.get("project_id") or projects.default_id) or {}
        if "serp_at" not in plan:  # what already ranks per keyword: fetched once per plan, then kept on it
            async with HttpClient(S(), transport=transport) as http:
                client = SerpClient(S(), http)
                if client.configured:
                    async with searches:
                        found = await collect_serp(plan, client)
                    if found:  # all searches failed (quota, outage): try again on the next download
                        plan["serp"], plan["serp_at"] = found, utc_now_iso()
                        await asyncio.to_thread(blog_plans.save, plan)
        text = build_skill(plan, project)
        name = skill_name(plan, project)
        return Response(text, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}-SKILL.md"'})

    @app.delete("/api/blog-plans/{plan_id}/items/{item_id}", status_code=204)
    async def delete_blog_plan_item(plan_id: str, item_id: str) -> Response:
        plan = await asyncio.to_thread(blog_plan_or_404, plan_id)
        keep = [i for i in plan["items"] if i["id"] != item_id]
        if len(keep) == len(plan["items"]):
            raise HTTPException(status_code=404, detail="Topic not found.")
        plan["items"] = keep
        await asyncio.to_thread(blog_plans.save, plan)
        return Response(status_code=204)

    @app.delete("/api/blog-plans/{plan_id}", status_code=204)
    async def delete_blog_plan(plan_id: str) -> Response:
        await asyncio.to_thread(blog_plan_or_404, plan_id)
        await asyncio.to_thread(blog_plans.delete, plan_id)
        return Response(status_code=204)

    @app.post("/api/campaign/blog")
    async def campaign_blog(body: BlogBody) -> dict:
        """The full article for one blog slot, in the project's field, checked for NMC claims and AI-sounding phrasing."""
        context = {"month": body.month, "territory": body.territory, "tone": body.tone,
                   "language_plan": body.language_plan, "regional_hook": body.regional_hook}
        async with blog_writers:
            try:
                return await blogwriter.write_blog(S(), body.slot, context, refresh=body.refresh,
                                                   clinic_facts=(projects.find(P()) or {}).get("clinic_facts") or "")
            except ScriptGenError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc

    campaigns = CampaignStore(table("campaigns"), folder=(audits_dir.parent / "campaigns") if audits_dir else None)

    def campaign_or_404(plan_id: str) -> dict:
        plan = campaigns.get(plan_id)
        if plan is None or not in_project(plan):
            raise HTTPException(status_code=404, detail="Campaign not found.")
        return plan

    @app.get("/api/campaigns")
    async def list_campaigns() -> dict:
        return {"items": await asyncio.to_thread(campaigns.list, P(), projects.default_id)}

    @app.get("/api/campaigns/{plan_id}")
    async def get_campaign(plan_id: str) -> dict:
        return await asyncio.to_thread(campaign_or_404, plan_id)

    @app.delete("/api/campaigns/{plan_id}", status_code=204)
    async def delete_campaign(plan_id: str) -> Response:
        campaign_or_404(plan_id)
        await asyncio.to_thread(campaigns.delete, plan_id)
        return Response(status_code=204)

    @app.post("/api/campaign")
    async def campaign(body: CampaignBody, http_request: Request) -> Any:
        return await respond(http_request, "campaign", campaign_work(body, http_request))

    async def campaign_work(body: CampaignBody, http_request: Request) -> dict:
        """Regional research (cached) + keywords (Studio or a fresh search) + Google Trends + social listening
        -> Claude plan with a brief per slot. Trends and social listening are optional; a plan is never refused
        because one of them is missing."""
        territory = _territory(body.territory)
        project = projects.find(P()) or {}
        body.topic = body.topic or S().specialty
        body.seed = body.seed or next(iter(project.get("sample_keywords") or []), None) or body.topic.split()[0].lower()
        try:
            regional_result = await regional_brief(S(), territory, body.month, tuple(body.channels))
        except ScriptGenError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if body.keywords:
            keywords, origin = [k.model_dump() for k in body.keywords], "studio"
        else:
            origin = "auto"
            place = territory.subdistrict or territory.district or territory.state
            source = "youtube" if body.channel == "youtube" else "google"
            async with searches:
                try:
                    research = await KeywordEngine(S(), transport=transport).run(KeywordRequest(
                        keyword=body.seed, source=source, country="in", language="en",
                        region=place if place and re.match(r"^[A-Za-z][A-Za-z0-9 .&'-]*$", place) else None))
                except (ValueError, FetchError) as exc:
                    research = {"keywords": [], "warnings": [str(exc)]}
            keywords = research.get("keywords", [])
        trends_result, trends_error = await campaign_trends(keywords, territory.state, body.seed, transport=transport,
                                                            serpapi_key=S().serpapi_api_key)
        try:
            result = await build_campaign(S(), territory, body.month, body.channel, body.per_week,
                                          regional_result, keywords, body.questions, body.topic,
                                          keyword_origin=origin, trends=trends_result, trends_error=trends_error,
                                          social=body.social.model_dump() if body.social else None,
                                          mix=body.mix)
        except ScriptGenError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        result["regional"] = regional_result
        result["keyword_count"] = len(keywords)
        user = getattr(http_request.state, "user", None)
        try:  # every plan is kept per project (Saved campaigns, and Claude through MCP); a failed save never costs the plan
            saved = await asyncio.to_thread(campaigns.save, prepare_campaign(result, project_id=P(),
                                                                            by=user["name"] if user else None))
            result["id"], result["created_at"] = saved["id"], saved["created_at"]
        except Exception:  # noqa: BLE001
            logging.getLogger("server").warning("campaign plan not saved", exc_info=True)
        return result

    @app.put("/api/campaigns/{plan_id}/items/{index}/article")
    async def save_campaign_article(plan_id: str, index: int, body: CampaignArticleBody, request: Request) -> dict:
        """A written blog article, kept with its slot so reopening the campaign never pays for it again."""
        if body.article is not None and len(json.dumps(body.article, ensure_ascii=False)) > 400_000:
            raise HTTPException(status_code=400, detail="The article is too large to save.")
        user = getattr(request.state, "user", None)
        async with calendar_locks.setdefault(f"campaign:{plan_id}", asyncio.Lock()):
            saved = await asyncio.to_thread(campaigns.get, plan_id)
            if not in_project(saved):
                raise HTTPException(status_code=404, detail="campaign not found")
            items = (saved.get("plan") or {}).get("items") or []
            if not 0 <= index < len(items):
                raise HTTPException(status_code=404, detail="slot not found")
            if body.article is None:
                items[index].pop("blog_article", None)
            else:
                items[index]["blog_article"] = {**body.article, "saved_by": user["name"] if user else None}
            await asyncio.to_thread(campaigns.save, saved)
        return {"saved": True, "written": sum(1 for i in items if i.get("blog_article"))}

    @app.post("/api/plan/xlsx")
    async def plan_xlsx(body: ExportBody) -> Response:
        if len(body.plan.get("items", [])) > 2000:
            raise HTTPException(status_code=400, detail="plan too large")
        content = plan_to_xlsx(body.plan, body.keywords, body.clusters)
        name = re.sub(r"[^a-z0-9]+", "-", str(body.plan.get("seed", "plan")).lower()).strip("-") or "plan"
        month = re.sub(r"[^0-9-]", "", str(body.plan.get("month", "")))
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="content-plan-{name}-{month}.xlsx"'})

    social_runs = SocialRunStore(table("social_runs"), folder=(audits_dir.parent / "social_runs") if audits_dir else None)

    @app.get("/api/social-runs")
    async def list_social_runs() -> dict:
        return {"items": await asyncio.to_thread(social_runs.list, P(), projects.default_id)}

    @app.post("/api/search")
    async def search(body: SearchBody, http_request: Request) -> Any:
        return await respond(http_request, "social", search_work(body, http_request))

    async def search_work(body: SearchBody, http_request: Request) -> dict:
        query, geo = body.query, None
        if body.location:
            place = resolve_place(body.location.replace(",", " "))
            # Every platform searches "<query> <place>"; Google also gets a canonical location when known.
            if body.location.lower() not in query.lower():
                query = f"{query} {body.location.replace(',', ' ')}"
            if place.get("state"):
                geo = ",".join(p for p in (place.get("city"), place["state"], "India") if p)
        request = SearchRequest(query=query, limit=body.limit, comments_per_item=body.comments,
                                hashtags=tuple(body.hashtags), geo_location=geo, time_range=body.time_range,
                                newest=body.order == "newest")
        async with searches:
            try:
                result = await Aggregator(S(), transport=transport).run(request, body.platforms)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        user = getattr(http_request.state, "user", None)
        try:  # keep the insights for later planning; a failed save never costs the user their results
            await asyncio.to_thread(social_runs.save, compact_run(result, project_id=P(), location=body.location,
                                                                  by=user["name"] if user else None))
        except Exception:  # noqa: BLE001
            logging.getLogger("server").warning("social listening run not saved", exc_info=True)
        return with_manual_answers(result)

    @app.get("/api/manual-answers")
    async def list_manual_answers() -> dict:
        """Every pasted answer, keyed by answer_key (also used to refresh results files opened from disk)."""
        return {"answers": {k: v["answers"] for k, v in manual.all(scope()).items()}}

    @app.put("/api/manual-answers")
    async def save_manual_answers(body: ManualAnswersBody) -> dict:
        return manual.set(body.source_url, body.question, body.answers, scope=scope())

    @app.post("/api/open-answers")
    async def open_answers(body: OpenAnswersBody) -> dict:
        """Claude-written answers for open queries, keyed by answer_key. generate=False only reads the cache."""
        items = [i.model_dump() for i in body.items]
        try:
            if body.generate:
                async with writing:
                    found = await answers_for(S(), ai_answers, items, generate=True, refresh=body.refresh,
                                              scope=scope())
            else:
                found = await answers_for(S(), ai_answers, items, generate=False, scope=scope())
        except ScriptGenError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"answers": found, "writer": bool(S().anthropic_api_key)}

    # ------------------------------------------------------------ YouTube account (connect from the UI)

    # YouTube and Google Analytics share one Google OAuth client and its registered callback; the sign-in's
    # state says which one it was for.
    analytics_states: set[str] = set()
    youtube_pages: dict[str, str] = {}  # sign-in state -> the page it started from (Reply queue or Projects)

    def finish_google(query: dict[str, str]) -> str:
        state = query.get("state", "")
        if state in analytics_states:
            analytics_states.discard(state)
            return finish_analytics(query)
        return finish_youtube(query)

    def finish_youtube(query: dict[str, str]) -> str:
        """Complete a sign-in from Google's callback; returns where to send the browser."""
        page = youtube_pages.pop(query.get("state", ""), "replies")
        pending = sign_ins.take(query.get("state", ""))
        if not pending:
            return f"/?youtube=expired#{page}"
        redirect, return_to, project_id = pending
        if query.get("error") or not query.get("code"):
            return f"{return_to}/?youtube=cancelled#{page}"
        try:
            got = exchange(S(), query["code"], redirect, transport=google_transport)
        except YouTubeAuthError as exc:
            logging.getLogger("server").warning("YouTube connect failed: %s", exc)
            return f"{return_to}/?youtube=failed#{page}"
        youtube_for(project_id or projects.default_id).save(got["refresh_token"], got["email"])
        return f"{return_to}/?youtube=connected#{page}"

    def finish_analytics(query: dict[str, str]) -> str:
        pending = sign_ins.take(query.get("state", ""))
        if not pending:
            return "/?analytics=expired#analytics"
        redirect, return_to, project_id = pending
        if query.get("error") or not query.get("code"):
            return f"{return_to}/?analytics=cancelled#analytics"
        try:
            got = exchange(S(), query["code"], redirect, transport=google_transport)
        except YouTubeAuthError as exc:
            logging.getLogger("server").warning("Google Analytics connect failed: %s", exc)
            return f"{return_to}/?analytics=failed#analytics"
        project_id = project_id or projects.default_id
        analytics_for(project_id).save(got["refresh_token"], got["email"])
        ga_reports.drop(project_id)
        return f"{return_to}/?analytics=connected#analytics"

    def google_sign_in(request: Request, kind: str, back: str = "replies") -> Response:
        """Send the browser to Google; kind is 'youtube' or 'analytics' (where the result is shown)."""
        page = (back if back in ("replies", "projects") else "replies") if kind == "youtube" else "analytics"
        if not client_configured(S()):
            return RedirectResponse(f"/?{kind}=no-client#{page}", status_code=303)
        base = str(request.base_url).rstrip("/")
        own_callback = f"{base}/api/youtube/callback"
        redirect = S().youtube_oauth_redirect_url or own_callback
        cb, own = urlsplit(redirect), urlsplit(own_callback)
        if (cb.hostname, cb.port) != (own.hostname, own.port) or cb.path != own.path:
            if cb.hostname not in ("localhost", "127.0.0.1") or cb.scheme != "http":
                return RedirectResponse(f"/?{kind}=bad-redirect#{page}", status_code=303)
            try:  # registered for another local port (e.g. the marketing app): answer there for this sign-in
                start_loopback(redirect, finish_google)
            except YouTubeAuthError:
                return RedirectResponse(f"/?{kind}=port-busy#{page}", status_code=303)
        state = sign_ins.new(redirect, base, P())
        if kind == "analytics":
            analytics_states.add(state)
            return RedirectResponse(ga.auth_url(S(), redirect, state), status_code=303)
        if len(youtube_pages) > 200:  # abandoned sign-ins
            youtube_pages.clear()
        youtube_pages[state] = page
        return RedirectResponse(auth_url(S(), redirect, state), status_code=303)

    @app.get("/api/youtube/account")
    async def youtube_account() -> dict:
        youtube = youtube_for(P())
        connected_in_env = bool(S().youtube_oauth_refresh_token) and not youtube.refresh_token
        return {**youtube.status(), "connected": bool(S().youtube_oauth_refresh_token),
                "source": "env" if connected_in_env else "app", "client_configured": client_configured(S())}

    @app.get("/api/youtube/connect", include_in_schema=False)
    async def youtube_connect(request: Request, back: str = "replies") -> Response:
        return google_sign_in(request, "youtube", back)

    @app.get("/api/youtube/callback", include_in_schema=False)
    async def youtube_callback(request: Request) -> Response:
        location = await asyncio.to_thread(finish_google, dict(request.query_params))
        return RedirectResponse(location, status_code=303)

    @app.delete("/api/youtube/account", status_code=204)
    async def youtube_disconnect() -> Response:
        youtube_for(P()).clear()
        return Response(status_code=204)

    # ------------------------------------------------------------ Google Analytics (GA4, read-only)

    @app.get("/api/analytics/account")
    async def analytics_account() -> dict:
        return {**analytics_for(P()).status(), "client_configured": client_configured(S()), "periods": list(ga.PERIODS)}

    @app.get("/api/analytics/connect", include_in_schema=False)
    async def analytics_connect(request: Request) -> Response:
        return google_sign_in(request, "analytics")

    @app.delete("/api/analytics/account", status_code=204)
    async def analytics_disconnect() -> Response:
        analytics_for(P()).clear()
        ga_reports.drop(P())
        return Response(status_code=204)

    def ga_client() -> ga.AnalyticsClient:
        token = analytics_for(P()).refresh_token
        if not token:
            raise HTTPException(status_code=409, detail="Connect Google Analytics for this project first.")
        return ga.AnalyticsClient(S(), token, transport=google_transport)

    @app.get("/api/analytics/properties")
    async def analytics_properties() -> dict:
        client = ga_client()
        try:
            found = await asyncio.to_thread(client.properties)
        except ga.AnalyticsError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"properties": found}

    @app.put("/api/analytics/property")
    async def analytics_property(body: PropertyBody) -> dict:
        pid = ga.property_id(body.property_id)
        if not pid:
            raise HTTPException(status_code=422, detail="That isn't a Google Analytics property id.")
        client = ga_client()
        try:  # only a property this sign-in can actually read
            found = {p["id"]: p for p in await asyncio.to_thread(client.properties)}
        except ga.AnalyticsError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if pid not in found:
            raise HTTPException(status_code=404, detail="The connected Google account can't read that property.")
        account = analytics_for(P())
        account.choose(pid, found[pid]["name"])
        ga_reports.drop(P())
        return account.status()

    @app.get("/api/analytics/report")
    async def analytics_report(days: int = 28, refresh: bool = False) -> dict:
        status = analytics_for(P()).status()
        pid = status.get("property_id")
        if not pid:
            raise HTTPException(status_code=409, detail="Choose a Google Analytics property first.")
        if days not in ga.PERIODS:
            raise HTTPException(status_code=422, detail=f"days must be one of {list(ga.PERIODS)}")
        key = (P(), pid, days)
        cached = None if refresh else ga_reports.get(key)
        if cached is None:
            client = ga_client()
            try:
                cached = {**await asyncio.to_thread(client.report, pid, days), "fetched_at": utc_now_iso()}
            except ga.AnalyticsError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            ga_reports.put(key, cached)
        return {**cached, "property_id": pid, "property_name": status.get("property_name")}

    # ------------------------------------------------------------ sign-in and accounts

    def account_call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Account not found.") from exc
        except AccountError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def is_https(request: Request) -> bool:
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"

    def on_server_machine(request: Request) -> bool:
        """Opened on the server itself (not through nginx): only then may the first admin be created in the browser."""
        host = request.client.host if request.client else ""
        return host in _LOOPBACK and not any(h in request.headers for h in _PROXY_HEADERS)

    def start_session(request: Request, response: Response, user: dict) -> None:
        sessions.revoke(request.cookies.get(SESSION_COOKIE))
        response.set_cookie(SESSION_COOKIE, sessions.create(user["id"]), max_age=sessions.lifetime, httponly=True,
                            samesite="lax", secure=is_https(request), path="/")

    @app.post("/api/auth/login")
    async def login(body: LoginBody, request: Request, response: Response) -> dict:
        wait = throttle.locked_for(body.email)
        if wait:
            raise HTTPException(status_code=429, detail=f"Too many wrong passwords. Try again in {wait // 60 + 1} minutes.")
        if not users.count():
            raise HTTPException(status_code=409, detail="No accounts exist yet. Open SEO Connect on the server "
                                                        "(http://127.0.0.1:8000) to create the first admin, or run: "
                                                        "python scripts/create_user.py --admin")
        user = await asyncio.to_thread(users.authenticate, body.email, body.password)  # scrypt is slow on purpose
        if not user:
            throttle.failed(body.email)
            raise HTTPException(status_code=401, detail="Wrong email or password, or the account is disabled.")
        throttle.succeeded(body.email)
        start_session(request, response, user)
        return {"user": public(user)}

    @app.post("/api/auth/setup")
    async def first_admin(body: UserCreateBody, request: Request, response: Response) -> dict:
        """First run only: create the first admin from a browser on the server machine, and sign them in."""
        if not on_server_machine(request):
            raise HTTPException(status_code=403, detail="The first admin can only be created on the server itself. "
                                                        "Run: python scripts/create_user.py --admin")
        async with setup_lock:  # two tabs submitting at once must not both become the "first" admin
            if users.count():
                raise HTTPException(status_code=409, detail="Setup is already done. Sign in instead.")
            user = await asyncio.to_thread(account_call, users.create, email=body.email, name=body.name,
                                           password=body.password, roles=[SUPER_ADMIN], projects=[ALL_PROJECTS],
                                           created_by="first-run setup")
        start_session(request, response, user)
        return {"user": public(user)}

    @app.post("/api/auth/logout", status_code=204)
    async def logout(request: Request) -> Response:
        sessions.revoke(request.cookies.get(SESSION_COOKIE))
        response = Response(status_code=204)
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @app.get("/api/auth/me")
    async def me(request: Request) -> dict:
        user = request.state.user
        setup = require_login and not user and not users.count()
        mine = accessible_projects(user) if user or not require_login else []
        return {"user": public(user) if user else None, "login_required": require_login,
                "setup_needed": setup, "setup_here": setup and on_server_machine(request),
                "permissions": sorted(perms_of(user)) if user else (list(rbac.ALL_TAGS) if not require_login else []),
                "role_names": [roles.get(r)["name"] for r in (user or {}).get("roles", []) if roles.exists(r)],
                "uploads": images.configured,
                "projects": [project_public(p) for p in mine], "project": request.state.project if mine else None}

    @app.put("/api/auth/me")
    async def update_me(body: ProfileBody, request: Request) -> dict:
        user = request.state.user
        if not user:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        return {"user": public(account_call(users.update, user["id"], acting_id=user["id"], name=body.name))}

    @app.post("/api/auth/password", status_code=204)
    async def change_password(body: PasswordChangeBody, request: Request) -> Response:
        user = request.state.user
        if not user:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        await asyncio.to_thread(account_call, users.change_own_password, user["id"], body.current_password,
                                body.new_password)
        sessions.revoke_user(user["id"], keep=request.cookies.get(SESSION_COOKIE))  # sign out other browsers
        return Response(status_code=204)

    @app.get("/api/users")
    async def list_users(request: Request) -> dict:
        return {"items": users.list()}

    @app.post("/api/users")
    async def create_user(body: UserCreateBody, request: Request) -> dict:
        admin = acting(request)
        check_grants(request, body.roles, body.projects)
        user = await asyncio.to_thread(account_call, users.create, email=body.email, name=body.name,
                                       password=body.password, roles=body.roles, projects=body.projects,
                                       created_by=admin.get("email"))
        return public(user)

    @app.patch("/api/users/{user_id}")
    async def update_user(user_id: str, body: UserUpdateBody, request: Request) -> dict:
        admin = acting(request)
        target = account_call(users.get, user_id)
        if not is_super_admin(admin) and is_super_admin(target):
            raise HTTPException(status_code=403, detail="Only a Super Admin can change a Super Admin's account.")
        check_grants(request, body.roles or [], body.projects or [])
        user = account_call(users.update, user_id, acting_id=admin["id"], name=body.name, roles=body.roles,
                            projects=body.projects, active=body.active)
        if not user["active"]:
            sessions.revoke_user(user_id)
        return public(user)

    @app.post("/api/users/{user_id}/password", status_code=204)
    async def reset_password(user_id: str, body: PasswordResetBody, request: Request) -> Response:
        if not is_super_admin(acting(request)) and is_super_admin(account_call(users.get, user_id)):
            raise HTTPException(status_code=403, detail="Only a Super Admin can reset a Super Admin's password.")
        await asyncio.to_thread(account_call, users.set_password, user_id, body.password)
        sessions.revoke_user(user_id)
        return Response(status_code=204)

    @app.delete("/api/users/{user_id}", status_code=204)
    async def delete_user(user_id: str, request: Request) -> Response:
        admin = acting(request)
        if not is_super_admin(admin) and is_super_admin(account_call(users.get, user_id)):
            raise HTTPException(status_code=403, detail="Only a Super Admin can delete a Super Admin.")
        account_call(users.delete, user_id, acting_id=admin["id"])
        sessions.revoke_user(user_id)
        return Response(status_code=204)

    # ------------------------------------------------------------ roles & permissions (marketing-agent model)

    def role_call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (KeyError, ValueError) as exc:
            if isinstance(exc, RoleError):
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            raise HTTPException(status_code=404, detail="Role not found.") from exc

    def role_id(raw: str) -> int:
        if not raw.isdigit() or not roles.exists(int(raw)):
            raise HTTPException(status_code=404, detail="Role not found.")
        return int(raw)

    @app.get("/api/rbac")
    async def rbac_catalog() -> dict:
        return {"pages": roles.catalog(), "actions": rbac.ACTIONS, "modules": rbac.MODULES,
                "types": list(rbac.ROLE_TYPES), "roles": roles.list_roles()}

    @app.get("/api/roles")
    async def list_roles() -> dict:
        return {"items": roles.list_roles()}

    @app.post("/api/roles")
    async def create_role(body: RoleBody, request: Request) -> dict:
        if body.type == rbac.SUPER_ADMIN_TYPE and not is_super_admin(acting(request)):
            raise HTTPException(status_code=403, detail="Only a Super Admin can create a Super Admin role.")
        return role_call(roles.create_role, name=body.name, description=body.description, rtype=body.type,
                         status=body.status, by=acting(request).get("email"))

    @app.patch("/api/roles/{raw_id}")
    async def update_role(raw_id: str, body: RoleUpdateBody, request: Request) -> dict:
        rid = role_id(raw_id)
        touches_super = body.type == rbac.SUPER_ADMIN_TYPE or rid in roles.super_admin_ids
        if touches_super and not is_super_admin(acting(request)):
            raise HTTPException(status_code=403, detail="Only a Super Admin can change a Super Admin role.")
        return role_call(roles.update_role, rid, name=body.name, description=body.description, rtype=body.type,
                         status=body.status, by=acting(request).get("email"))

    @app.get("/api/roles/{raw_id}/permissions")
    async def role_permissions(raw_id: str) -> dict:
        rid = role_id(raw_id)
        return {"role": roles.role_view(roles.get(rid)), "pages": roles.catalog(),
                "granted": sorted(roles.role_permissions.get(rid, set()))}

    @app.put("/api/roles/{raw_id}/permissions")
    async def save_role_permissions(raw_id: str, body: RolePermissionsBody, request: Request) -> dict:
        rid = role_id(raw_id)
        me = acting(request)
        if require_login and not is_super_admin(me):
            wanted = {roles.tag_of(i) for i in body.page_action_ids} - {None}
            if wanted - perms_of(me):
                raise HTTPException(status_code=403, detail="You can't grant permissions you don't have yourself.")
        return role_call(roles.set_role_permissions, rid, body.page_action_ids, by=me.get("email"))

    @app.delete("/api/roles/{raw_id}", status_code=204)
    async def delete_role(raw_id: str) -> Response:
        role_call(roles.delete_role, role_id(raw_id))
        return Response(status_code=204)

    # ------------------------------------------------------------ profile photo + project image (S3)

    def upload(folder: str, name: str, data_url: str) -> str:
        try:
            return images.upload_image(folder, name, data_url)
        except StorageError as exc:
            raise HTTPException(status_code=400 if images.configured else 503, detail=str(exc)) from exc

    @app.post("/api/auth/me/avatar")
    async def upload_avatar(body: ImageBody, request: Request) -> dict:
        user = request.state.user
        if not user:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        url = await asyncio.to_thread(upload, f"users/{user['id']}", "avatar", body.image)
        old = user.get("image")
        updated = account_call(users.set_image, user["id"], url)
        await asyncio.to_thread(images.delete_url, old)
        return {"user": public(updated)}

    @app.delete("/api/auth/me/avatar")
    async def remove_avatar(request: Request) -> dict:
        user = request.state.user
        if not user:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        old = user.get("image")
        updated = account_call(users.set_image, user["id"], None)
        await asyncio.to_thread(images.delete_url, old)
        return {"user": public(updated)}

    # ------------------------------------------------------------ projects

    def project_call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc
        except ProjectError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def project_view(project: dict) -> dict:
        yt = youtube_for(project["id"]).status()
        cfg = settings_for(project["id"])
        return {**project_public(project), "youtube": {"connected": bool(cfg.youtube_oauth_refresh_token),
                                                         "email": yt.get("email")},
                "posting": capabilities(cfg)}

    def items_in(project_id: str) -> int:
        owner = lambda x: (x.get("project_id") or projects.default_id) == project_id  # noqa: E731
        audits_n = (sum(1 for _, m in audit_table.list_meta(5000) if m and owner(m)) if audit_table is not None
                    else sum(1 for a in audits.values() if owner(a)))
        others = sum(len(st.list(project_id, projects.default_id))
                     for st in (blog_plans, campaigns, calendars, social_runs))
        return (sum(1 for s in store.list() if owner(s)) + len(replies.list(project_id, projects.default_id)) + audits_n
                + others)

    @app.get("/api/projects")
    async def list_projects(request: Request) -> dict:
        user = getattr(request.state, "user", None)
        mine = accessible_projects(user)
        return {"items": [project_view(p) for p in mine], "current": request.state.project if mine else None}

    @app.get("/api/projects/{project_id}")
    async def get_project(project_id: str, request: Request) -> dict:
        user = getattr(request.state, "user", None)
        if require_login and not can_open(user, project_id):
            raise HTTPException(status_code=404, detail="Project not found.")
        return project_view(project_call(projects.get, project_id))

    @app.post("/api/projects")
    async def create_project(body: ProjectBody, request: Request) -> dict:
        if not body.name:
            raise HTTPException(status_code=422, detail="Give the project a name.")
        me = acting(request)
        project = project_call(projects.create, body.model_dump(exclude_none=True), by=me.get("email"))
        if require_login and me.get("id") and not can_open(me, project["id"]):  # the creator can always open what they made
            account_call(users.update, me["id"], projects=[*me.get("projects", []), project["id"]], acting_id=me["id"])
        return project_view(project)

    @app.patch("/api/projects/{project_id}")
    async def update_project(project_id: str, body: ProjectBody, request: Request) -> dict:
        user = getattr(request.state, "user", None)
        if require_login and not can_open(user, project_id):
            raise HTTPException(status_code=404, detail="Project not found.")
        return project_view(project_call(projects.update, project_id, body.model_dump(exclude_none=True)))

    @app.post("/api/projects/{project_id}/image")
    async def upload_project_image(project_id: str, body: ImageBody, request: Request) -> dict:
        user = getattr(request.state, "user", None)
        if require_login and not can_open(user, project_id):
            raise HTTPException(status_code=404, detail="Project not found.")
        project = project_call(projects.get, project_id)
        url = await asyncio.to_thread(upload, f"projects/{project_id}", "image", body.image)
        old = project.get("image")
        updated = project_call(projects.set_image, project_id, url)
        await asyncio.to_thread(images.delete_url, old)
        return project_view(updated)

    @app.delete("/api/projects/{project_id}/image")
    async def remove_project_image(project_id: str, request: Request) -> dict:
        user = getattr(request.state, "user", None)
        if require_login and not can_open(user, project_id):
            raise HTTPException(status_code=404, detail="Project not found.")
        project = project_call(projects.get, project_id)
        old = project.get("image")
        updated = project_call(projects.set_image, project_id, None)
        await asyncio.to_thread(images.delete_url, old)
        return project_view(updated)

    @app.delete("/api/projects/{project_id}", status_code=204)
    async def delete_project(project_id: str, request: Request) -> Response:
        user = getattr(request.state, "user", None)
        if require_login and not can_open(user, project_id):
            raise HTTPException(status_code=404, detail="Project not found.")
        project_call(projects.delete, project_id, items_in(project_id))
        youtube_for(project_id).clear()
        analytics_for(project_id).clear()  # the Google Analytics sign-in goes with the project
        ga_reports.drop(project_id)
        return Response(status_code=204)

    # ------------------------------------------------------------ reply queue (ORM)

    def reply_call(fn, *args):
        try:
            if args and fn is not replies.add and replies.project_of(args[0], projects.default_id) != P():
                raise KeyError(args[0])  # another project's reply: as if it didn't exist
            return fn(*args)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Reply not found.") from exc
        except ReplyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/replies")
    async def list_replies() -> dict:
        return {"items": replies.list(P(), projects.default_id), "capabilities": capabilities(S()), "brand_name": S().brand_name,
                "daily_limit": S().reply_daily_limit, "drafting": bool(S().anthropic_api_key)}

    @app.post("/api/replies")
    async def add_reply(body: ReplyAddBody) -> dict:
        return replies.add(project_id=P(), question=body.question, platform=body.platform, record_type=body.record_type,
                           source_url=body.source_url, graph_id=body.graph_id, context=body.context,
                           reply=body.reply)

    @app.post("/api/replies/{item_id}/draft")
    async def draft_reply_route(item_id: str) -> dict:
        item = reply_call(replies.get, item_id)
        try:
            drafted = await draft_reply(S(), item)
        except ScriptGenError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return reply_call(replies.set_draft, item_id, drafted)

    @app.put("/api/replies/{item_id}")
    async def edit_reply(item_id: str, body: ReplyEditBody) -> dict:
        return reply_call(replies.edit, item_id, body.reply)

    @app.post("/api/replies/{item_id}/approve")
    async def approve_reply(item_id: str, body: ReplyApproveBody, request: Request) -> dict:
        return reply_call(replies.approve, item_id, actor(request, body.approver))

    @app.post("/api/replies/{item_id}/post")
    async def post_reply(item_id: str, body: ReplyPostBody, request: Request) -> dict:
        try:
            if replies.project_of(item_id, projects.default_id) != P():
                raise KeyError(item_id)
            return await replies.post(item_id, actor(request, body.by), transport=transport)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Reply not found.") from exc
        except ReplyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/replies/{item_id}/mark-posted")
    async def mark_reply_posted(item_id: str, body: ReplyMarkPostedBody, request: Request) -> dict:
        return reply_call(replies.mark_posted, item_id, body.url, actor(request, body.by))

    @app.delete("/api/replies/{item_id}", status_code=204)
    async def delete_reply(item_id: str) -> Response:
        reply_call(replies.delete, item_id)
        return Response(status_code=204)

    # ------------------------------------------------------------ Claude access: personal tokens + MCP server

    tokens = ApiTokenStore(table("api_tokens"), path=users_file.with_name("api_tokens.json") if users_file else None)

    def mcp_url(request: Request) -> str:
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        return f"{proto}://{request.headers.get('host') or request.url.netloc}/mcp"

    def token_owner(request: Request) -> dict:
        user = request.state.user
        if not user:
            raise HTTPException(status_code=400, detail="Tokens belong to an account: sign in to create one.")
        return user

    @app.get("/api/tokens")
    async def list_tokens(request: Request) -> dict:
        user = token_owner(request)
        mine = await asyncio.to_thread(tokens.list, user["id"])
        return {"items": [token_public(r) for r in mine], "mcp_url": mcp_url(request)}

    @app.post("/api/tokens")
    async def create_token(body: TokenBody, request: Request) -> dict:
        user = token_owner(request)
        try:
            record, token = await asyncio.to_thread(tokens.create, user["id"], body.name)
        except TokenError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"token": token, "item": token_public(record), "mcp_url": mcp_url(request)}

    @app.post("/api/tokens/revoke", status_code=204)
    async def revoke_token(body: TokenRevokeBody, request: Request) -> Response:
        user = token_owner(request)
        if not await asyncio.to_thread(tokens.revoke, user["id"], body.id):
            raise HTTPException(status_code=404, detail="Token not found.")
        return Response(status_code=204)

    def mcp_project(caller: dict, ref: Any) -> dict:
        """The project a tool reads: the one named (id or name) if the account can open it, else its default."""
        mine = accessible_projects(caller)
        if not mine:
            raise ToolError("This account hasn't been given access to any project. Ask an admin.")
        if ref:
            want = str(ref).strip().casefold()
            hit = next((p for p in mine if p["id"].casefold() == want or str(p.get("name", "")).casefold() == want), None)
            if hit is None:
                raise ToolError(f"No project '{ref}' that this account can open. Call list_projects for the ids.")
            return hit
        return next((p for p in mine if p["id"] == projects.default_id), mine[0])

    def owned(item: dict | None, project: dict) -> bool:
        return item is not None and (item.get("project_id") or projects.default_id) == project["id"]

    PROJECT_ARG = {"project": {"type": "string", "description": "Project id or name from list_projects (optional)."}}
    ID_ARG = {"id": {"type": "string", "description": "The id from the matching list_ tool."}}

    async def t_projects(args: dict, caller: dict) -> dict:
        return {"projects": [{k: p.get(k) for k in ("id", "name", "brand_name", "website", "specialty")}
                             for p in accessible_projects(caller)], "default": mcp_project(caller, None)["id"]}

    def lister(fn):
        async def run(args: dict, caller: dict) -> dict:
            project = mcp_project(caller, args.get("project"))
            return {"project": project["id"], "items": await asyncio.to_thread(fn, project)}
        return run

    def getter(fn, what: str):
        async def run(args: dict, caller: dict) -> dict:
            project = mcp_project(caller, args.get("project"))
            item = await asyncio.to_thread(fn, str(args["id"]))
            if not owned(item, project):
                raise ToolError(f"No {what} with id '{args['id']}' in project {project['id']}.")
            return item
        return run

    def keyword_runs(project: dict) -> list[dict]:
        return [s for s in store.list() if (s.get("project_id") or projects.default_id) == project["id"]]

    async def t_trends(args: dict, caller: dict) -> dict:
        keywords = [str(k).strip()[:80] for k in (args.get("keywords") or []) if str(k).strip()][:5]
        if not keywords:
            raise ToolError("Give 1 to 5 keywords.")
        state, city = args.get("state") or None, args.get("city") or None
        timeframe = args.get("timeframe") or "year"
        for value in (state, city):
            if value and not re.fullmatch(_PLACE, str(value)):
                raise ToolError("State and city may only contain letters, spaces and . , & ' -")
        project = mcp_project(caller, args.get("project"))
        try:
            if os.getenv("SEO_CONNECT_DUMMY_DATA") == "1":
                return dummy_trends(keywords, state, timeframe, city if state else None)
            return await google_trends(keywords, state, timeframe, serpapi_key=settings_for(project["id"]).serpapi_api_key,
                                       city=city if state else None)
        except TrendsError as exc:
            raise ToolError(str(exc)) from exc

    async def t_trending(args: dict, caller: dict) -> dict:
        geo = str(args.get("country") or "IN")
        if os.getenv("SEO_CONNECT_DUMMY_DATA") == "1":
            return dummy_trending(geo)
        return await trending_now(settings_for(mcp_project(caller, None)["id"]), geo, transport=transport)

    def caller_name(caller: dict) -> str | None:
        return caller.get("name") or caller.get("email")

    async def t_research(args: dict, caller: dict) -> dict:
        project = mcp_project(caller, args.get("project"))
        seed = str(args.get("keyword") or "").strip()[:100]
        region = (str(args.get("region") or "").strip() or None)
        if region and not re.fullmatch(_PLACE, region):
            raise ToolError("Region may only contain letters, spaces and . , & ' -")
        request = KeywordRequest(keyword=seed, source=args.get("source") or "google",
                                 country=str(args.get("country") or "in").lower()[:2],
                                 language=str(args.get("language") or "en").lower()[:5], region=region)
        try:
            async with searches:
                result = await KeywordEngine(settings_for(project["id"]), transport=transport).run(request)
        except (ValueError, FetchError) as exc:
            raise ToolError(str(exc)) from exc
        run_id = store.save({**result, "project_id": project["id"]})
        per_stage: dict[str, list[str]] = {f: [] for f in FUNNEL_STAGES}
        for k in sorted(result.get("keywords", []), key=lambda k: k.get("position") or 99):
            stage = {"awareness": "TOFU", "consideration": "MOFU", "decision": "BOFU"}.get(k.get("funnel"), "TOFU")
            if len(per_stage[stage]) < 40:
                per_stage[stage].append(k["keyword"])
        return {"id": run_id, "project": project["id"], "keyword": result.get("keyword"), "source": request.source,
                "total_keywords": result.get("total_keywords"), "counts": result.get("counts"),
                "intents": result.get("intents"), "top_keywords_by_funnel": per_stage,
                "clusters": [{"topic": c.get("topic"), "size": c.get("size"), "examples": c.get("keywords", [])[:8]}
                             for c in result.get("clusters", [])[:25]],
                "people_also_ask": [q.get("question") for q in result.get("people_also_ask", [])][:15],
                "note": "Saved as a research run. Full list: get_keyword_research with this id."}

    def calendar_reply(cal: dict, project: dict, *, with_guide: bool) -> dict:
        items = cal["plan"].get("items", [])
        out = {"id": cal["id"], "project": project["id"], "seed": cal.get("seed"), "month": cal.get("month"),
               "region": cal.get("region"), "funnel_mix": cal["plan"].get("funnel_mix"),
               "funnel_split": cal["plan"].get("funnel_split"), **progress(cal),
               "posts": [post_view(i) for i in items]}
        if with_guide:
            out["guide"] = brief_guide(project, for_institution(SYSTEM_PROMPT, settings_for(project["id"])))
        return out

    async def t_create_calendar(args: dict, caller: dict) -> dict:
        project = mcp_project(caller, args.get("project"))
        try:
            body = PlanBody(keyword=args.get("keyword") or "", month=args.get("month") or "",
                            region=args.get("region") or None, country=args.get("country") or "in",
                            language=args.get("language") or "en",
                            cadence=args.get("cadence") or dict(DEFAULT_CADENCE), funnel_mix=args.get("funnel_mix"))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        try:
            made = await make_calendar(settings_for(project["id"]), project["id"], caller_name(caller),
                                       keyword=body.keyword, month=body.month, cadence=body.cadence,
                                       region=body.region, country=body.country, language=body.language,
                                       funnel_mix=body.funnel_mix)
        except (ValueError, FetchError) as exc:
            raise ToolError(str(exc)) from exc
        return calendar_reply(made["calendar"], project, with_guide=True)

    def mcp_calendar(args: dict, caller: dict) -> tuple[dict, dict]:
        project = mcp_project(caller, args.get("project"))
        cal = calendars.get(str(args.get("id") or ""))
        if not owned(cal, project):
            raise ToolError(f"No calendar with id '{args.get('id')}' in project {project['id']}. Call list_calendars.")
        return cal, project

    async def t_get_calendar(args: dict, caller: dict) -> dict:
        cal, project = await asyncio.to_thread(mcp_calendar, args, caller)
        out = calendar_reply(cal, project, with_guide=bool(args.get("include_guide", True)))
        if args.get("include_content"):
            out["content"] = {i["id"]: i["brief"]["content"] for i in cal["plan"].get("items", [])
                              if (i.get("brief") or {}).get("content")}
        return out

    async def t_save_posts(args: dict, caller: dict) -> dict:
        posts = args.get("posts")
        if not isinstance(posts, list) or not posts:
            raise ToolError("Send `posts`: a list of up to 20 posts, each with the item_id from get_calendar.")
        if len(posts) > MAX_POSTS_PER_SAVE:
            raise ToolError(f"At most {MAX_POSTS_PER_SAVE} posts per call: send the rest in another call.")
        async with calendar_locks.setdefault(str(args.get("id")), asyncio.Lock()):  # one writer per calendar
            cal, project = await asyncio.to_thread(mcp_calendar, args, caller)
            result = apply_posts(cal, posts, by=caller_name(caller))
            if result["saved"]:
                await asyncio.to_thread(calendars.save, cal)
        left = [i["id"] for i in cal["plan"].get("items", []) if not (i.get("brief") or {}).get("content")]
        return {**result, "next_to_write": left[:MAX_POSTS_PER_SAVE]}

    async def t_export_link(args: dict, caller: dict) -> dict:
        cal, project = await asyncio.to_thread(mcp_calendar, args, caller)
        base = MCP_BASE.get() or ""
        return {"url": f"{base}/api/calendars/{cal['id']}/xlsx?project={project['id']}", **progress(cal),
                "note": "Opens in a browser signed in to SEO Connect (same account, with access to this project)."}

    perm = lambda *tags: frozenset(tags)  # noqa: E731 - any one of these permissions
    CAL_ID = {"id": {"type": "string", "description": "Calendar id from create_calendar or list_calendars."}}
    POST_SCHEMA = {"type": "object", "required": ["item_id"], "properties": {
        "item_id": {"type": "string"}, "title": {"type": "string"}, "hook": {"type": "string"},
        "script": {"type": "array", "items": {"type": "object", "properties": {
            "scene": {"type": "string"}, "visual": {"type": "string"}, "voiceover": {"type": "string"},
            "on_screen_text": {"type": "string"}}}},
        "outline": {"type": "array", "items": {"type": "object", "properties": {
            "part": {"type": "string"}, "purpose": {"type": "string"}}}},
        "slides": {"type": "array", "items": {"type": "object", "properties": {
            "slide": {"type": "string"}, "headline": {"type": "string"}, "text": {"type": "string"}}}},
        "on_screen_text": {"type": "string"}, "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}}, "cta": {"type": "string"},
        "language": {"type": "string"}, "image_prompt": {"type": "string"}, "notes": {"type": "string"},
        "content_class": {"type": "string", "enum": ["A", "B", "C"]},
        "placeholders": {"type": "array", "items": {"type": "string"}}}}
    # the connector's logo: the small mark inline (shows even when Claude can't reach this host), the large one by URL
    small_logo = "data:image/png;base64," + base64.b64encode((UI_DIR / "brand" / "mcp-logo-64.png").read_bytes()).decode()

    def mcp_icons() -> list[dict]:
        icons = [{"src": small_logo, "mimeType": "image/png", "sizes": ["64x64"]}]
        if (base := MCP_BASE.get()).startswith("https://"):
            icons.append({"src": f"{base}/static/brand/mcp-logo-512.png", "mimeType": "image/png", "sizes": ["512x512"]})
        return icons

    mcp_server = McpServer("seo-connect", "1.0", MCP_INSTRUCTIONS, allowed=lambda user, tags: bool(tags & perms_of(user)),
                           title="SEO Connect", icons=mcp_icons, website=lambda: MCP_BASE.get() or "", tools=[
        Tool("list_projects", "The projects (brands / institutions) this account can open, and the default one.", t_projects),
        Tool("list_blog_plans", "Saved blog plans of a project, newest first: month, place, topic count and funnel split.",
             lister(lambda p: blog_plans.list(p["id"], projects.default_id)), PROJECT_ARG, permission=perm("CAMPAIGNS_BLOGS_VIEW")),
        Tool("get_blog_plan", "One blog plan in full: every day's topic with its funnel stage (TOFU / MOFU / BOFU), title, "
             "local-language title, target and secondary keywords, intent, angle, questions to answer, and the research "
             "it was built from (searches, trends, social listening, local events).",
             getter(blog_plans.get, "blog plan"), {**ID_ARG, **PROJECT_ARG}, ["id"], perm("CAMPAIGNS_BLOGS_VIEW")),
        Tool("list_campaigns", "Saved campaign plans of a project, newest first: channel, territory, month, slot count and funnel split.",
             lister(lambda p: campaigns.list(p["id"], projects.default_id)), PROJECT_ARG, permission=perm("CAMPAIGNS_PLANNER_VIEW")),
        Tool("get_campaign", "One campaign plan in full: strategy, the calendar with a deliverable brief per slot (format, "
             "funnel stage, keyword, hooks, outline, NMC class), Google Ads groups, compliance checks and the regional research.",
             getter(campaigns.get, "campaign"), {**ID_ARG, **PROJECT_ARG}, ["id"], perm("CAMPAIGNS_PLANNER_VIEW")),
        Tool("list_keyword_research", "Saved keyword research runs of a project, newest first: seed keyword, source, region and counts.",
             lister(keyword_runs), PROJECT_ARG, permission=perm("RESEARCH_KEYWORDS_VIEW")),
        Tool("get_keyword_research", "One keyword research run in full: every keyword with its group, modifier, search intent "
             "and funnel stage, the topic clusters, and People also ask when it was collected.",
             getter(store.get, "keyword research run"), {**ID_ARG, **PROJECT_ARG}, ["id"], perm("RESEARCH_KEYWORDS_VIEW")),
        Tool("list_social_listening", "Saved social listening runs of a project, newest first: query, place, platforms and counts.",
             lister(lambda p: social_runs.list(p["id"], projects.default_id)), PROJECT_ARG,
             permission=perm("RESEARCH_SOCIAL_VIEW", "CAMPAIGNS_BLOGS_VIEW")),
        Tool("get_social_listening", "One social listening run: open audience questions, pain points, trending topics and sentiment.",
             getter(social_runs.get, "social listening run"), {**ID_ARG, **PROJECT_ARG}, ["id"],
             perm("RESEARCH_SOCIAL_VIEW", "CAMPAIGNS_BLOGS_VIEW")),
        Tool("get_google_trends", "Live Google Trends for up to 5 keywords: interest over time (100 = peak), summary per keyword "
             "(rising / falling), interest by region and related top / rising searches. Uses the project's Trends quota.",
             t_trends, {"keywords": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 5},
                        "state": {"type": "string", "description": "Indian state for a state-level view (optional)."},
                        "city": {"type": "string", "description": "City inside that state to rank (optional)."},
                        "timeframe": {"type": "string", "enum": ["day", "week", "month", "quarter", "year", "5years"]},
                        **PROJECT_ARG}, ["keywords"], perm("RESEARCH_TRENDS_RUN")),
        Tool("get_trending_now", "What is trending right now on any topic: Google searches (with news), YouTube most popular "
             "and Reddit hot posts.", t_trending,
             {"country": {"type": "string", "description": "Two-letter country code, default IN."}},
             permission=perm("RESEARCH_TRENDS_VIEW")),
        Tool("run_keyword_research", "Run new keyword research (Google or YouTube autocomplete, 100+ modifiers) for a "
             "project and save it: totals, the top keywords per funnel stage (TOFU / MOFU / BOFU), topic clusters "
             "and People also ask. Uses no AI.", t_research,
             {"keyword": {"type": "string", "description": "Seed keyword, e.g. 'ivf' or 'ivf cost'."},
              "source": {"type": "string", "enum": ["google", "youtube"]},
              "region": {"type": "string", "description": "City or state for local searches, e.g. 'Kolkata' (optional)."},
              "country": {"type": "string", "description": "Two-letter country code, default 'in'."},
              "language": {"type": "string", "description": "Language code, default 'en'."}, **PROJECT_ARG},
             ["keyword"], perm("RESEARCH_KEYWORDS_RUN"), read_only=False),
        Tool("create_calendar", "Build and save a monthly content calendar for a project from fresh keyword research "
             "(Google + YouTube), with a TOFU / MOFU / BOFU mix and state festivals. Returns every post (id, date, "
             "channel, format, funnel stage, keyword, title) and the writing guide. Then write the posts and save "
             "them with save_calendar_posts.", t_create_calendar,
             {"keyword": {"type": "string", "description": "Seed keyword, e.g. 'ivf'."},
              "month": {"type": "string", "description": "YYYY-MM, e.g. 2027-01."},
              "region": {"type": "string", "description": "City or state (optional): local searches and festivals."},
              "cadence": {"type": "object", "description": "Posts per week per channel (0-7): instagram, youtube, "
                          "blog, facebook, gbp. Default instagram 4, youtube 2, blog 3, facebook 2, gbp 1.",
                          "additionalProperties": {"type": "integer"}},
              "funnel_mix": {"type": "object", "description": "Percent of posts per stage, e.g. "
                             "{\"TOFU\": 40, \"MOFU\": 35, \"BOFU\": 25} (the default).",
                             "additionalProperties": {"type": "integer"}},
              "country": {"type": "string"}, "language": {"type": "string"}, **PROJECT_ARG},
             ["keyword", "month"], perm("CAMPAIGNS_CALENDAR_RUN"), read_only=False),
        Tool("list_calendars", "Saved content calendars of a project, newest first: seed, month, funnel split and how "
             "many posts are written.", lister(lambda p: calendars.list(p["id"], projects.default_id)), PROJECT_ARG,
             permission=perm("CAMPAIGNS_CALENDAR_VIEW")),
        Tool("get_calendar", "One content calendar: every post with its id, date, channel, format, funnel stage, keyword, "
             "title and whether it is written, plus the writing guide. include_content adds what was written.",
             t_get_calendar, {**CAL_ID, "include_guide": {"type": "boolean"}, "include_content": {"type": "boolean"},
                              **PROJECT_ARG}, ["id"], perm("CAMPAIGNS_CALENDAR_VIEW")),
        Tool("save_calendar_posts", "Save the content you wrote for up to 20 posts of a calendar (hook, script / "
             "outline / slides, on-screen text, caption, hashtags, CTA, language, image prompt, notes). Each post "
             "is checked for NMC claim patterns; refused posts come back with the reason. Returns what is left.",
             t_save_posts, {**CAL_ID, "posts": {"type": "array", "items": POST_SCHEMA, "maxItems": MAX_POSTS_PER_SAVE},
                            **PROJECT_ARG}, ["id", "posts"], perm("CAMPAIGNS_CALENDAR_RUN"), read_only=False),
        Tool("get_calendar_export_link", "Download link for a calendar's Excel: Read Me, Calendar (hook, script, "
             "caption, CTA, status per post), Month View, Summary and Search Insights.", t_export_link,
             {**CAL_ID, **PROJECT_ARG}, ["id"], perm("CAMPAIGNS_CALENDAR_VIEW")),
    ])

    def mcp_caller(request: Request) -> dict | None:
        header = request.headers.get("authorization") or ""
        token = header[7:].strip() if header[:7].lower() == "bearer " else None
        user = users.find(tokens.user_for(token)) if token else None
        return user if user and user.get("active") else None

    @app.post("/mcp", include_in_schema=False)
    async def mcp_endpoint(request: Request) -> Response:
        MCP_BASE.set(mcp_url(request).removesuffix("/mcp"))  # for links the tools hand out
        caller = await asyncio.to_thread(mcp_caller, request)
        if caller is None:
            return JSONResponse({"error": "invalid_token",
                                 "error_description": "Create a token under My account → Claude access, and send it as "
                                                      "'Authorization: Bearer <token>'."},
                                status_code=401, headers={"WWW-Authenticate": 'Bearer realm="SEO Connect"'})
        try:
            message = json.loads(await request.body())
        except ValueError:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                                status_code=400)
        if isinstance(message, list):
            answers = [a for m in message if (a := await mcp_server.handle(m, caller)) is not None]
            return JSONResponse(answers) if answers else Response(status_code=202)
        answer = await mcp_server.handle(message, caller)
        return JSONResponse(answer) if answer is not None else Response(status_code=202)

    @app.api_route("/mcp", methods=["GET", "DELETE"], include_in_schema=False)
    async def mcp_no_stream() -> Response:
        return Response(status_code=405, headers={"Allow": "POST"})

    app.mount("/static", StaticFiles(directory=UI_DIR), name="static")
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the SEO Connect web UI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--open", action="store_true", help="open the UI in your browser")
    parser.add_argument("--no-login", action="store_true",
                        help="local development only: skip sign-in (loopback host only)")
    parser.add_argument("--dummy-data", action="store_true",
                        help="local development only: Trends shows made-up data instead of calling Google")
    args = parser.parse_args()
    if args.dummy_data:
        os.environ["SEO_CONNECT_DUMMY_DATA"] = "1"
        import importlib
        import sys
        sys.modules.setdefault("server", sys.modules[__name__])  # the dummy modules patch names imported into this module
        for name in ("dummy_research", "dummy_campaign", "dummy_content"):
            try:
                importlib.import_module(f"seo_connect.{name}").install()
            except ModuleNotFoundError as exc:
                if exc.name != f"seo_connect.{name}":
                    raise
    if args.no_login and args.host not in _LOOPBACK:
        raise SystemExit("--no-login is only allowed when listening on 127.0.0.1/localhost.")
    if args.dummy_data and args.host not in _LOOPBACK:
        raise SystemExit("--dummy-data is only allowed when listening on 127.0.0.1/localhost (it shows every "
                         "project's data to everyone).")
    use_system_certificates()  # corporate HTTPS inspection: trust the Windows certificate store

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs full URLs incl. API keys

    allowed = None
    # Behind a reverse proxy (nginx) the app binds to 127.0.0.1 but receives the public Host header.
    extra_hosts = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()]
    if extra_hosts:
        allowed = ["127.0.0.1", "localhost", "[::1]", *extra_hosts]
    if args.host not in _LOOPBACK:
        logging.warning("Listening on %s over plain HTTP. Passwords cross the network unencrypted unless nginx "
                        "terminates HTTPS in front of this server.", args.host)
        if args.host not in ("0.0.0.0", "::"):
            allowed = [*(allowed or ["127.0.0.1", "localhost", "[::1]"]), args.host]
        elif not extra_hosts:
            # Accepting any Host header would switch off DNS-rebinding protection: name the hosts instead.
            raise SystemExit("Listening on all interfaces needs ALLOWED_HOSTS in .env: the names or IPs people use "
                             "to open SEO Connect, e.g. ALLOWED_HOSTS=seo.example.com,10.0.0.5 (use * only if "
                             "you accept the risk).")

    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}"
    settings = Settings.from_env(args.env_file)
    try:
        db = database.connect(settings)
    except Exception as exc:  # noqa: BLE001 - startup: explain, don't dump a traceback with connection details
        raise SystemExit(f"Can't reach the database {settings.db_name} at {settings.db_host}:{settings.db_port} "
                         f"({type(exc).__name__}). If it is the UAT server, check the SSH tunnel on port "
                         f"{settings.db_port} is running, or remove DB_HOST from .env to use local files.") from None
    if db is not None and args.dummy_data:
        raise SystemExit("--dummy-data can't run against a database: remove DB_HOST from .env for a demo.")
    if db is not None:
        trends_module.CACHE_TABLE = regional_research.CACHE_TABLE = blogwriter.CACHE_TABLE = db.table("cache")
        print(f"Database: PostgreSQL {settings.db_name} at {settings.db_host}:{settings.db_port}")
    else:
        print("Database: none (DB_HOST not set) - using JSON files in data/")
    print(f"SEO Connect: {url}")
    if args.no_login:
        print("WARNING: sign-in is OFF (--no-login). Local development only.")
    if not UserStore(USERS_FILE, table=db.table("users") if db else None).count():
        print("No accounts yet. Open the page on this machine to create the first admin.")
    if args.open:
        webbrowser.open(url)
    uvicorn.run(create_app(settings, allowed_hosts=allowed, store_dir=DATA_DIR, db=db,
                           manual_answers_file=MANUAL_ANSWERS_FILE, replies_file=REPLIES_FILE,
                           ai_answers_file=AI_ANSWERS_FILE, youtube_account_file=YOUTUBE_ACCOUNT_FILE,
                           require_login=not args.no_login, users_file=USERS_FILE, audits_dir=AUDITS_DIR, roles_file=ROLES_FILE, projects_file=PROJECTS_FILE),
                host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
