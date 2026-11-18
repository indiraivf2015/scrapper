"""Google Analytics 4 for a project: connect with Google, pick a property, read the reports that matter for SEO.

Sign-in reuses the YouTube OAuth client (same Google Cloud project, same registered callback); only the scope
differs. The Google Cloud project needs the "Google Analytics Data API" and "Google Analytics Admin API" enabled.
Read-only: nothing is ever written to Analytics.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from .config import Settings
from .youtube_account import AUTH_URL, TOKEN_URL, YouTubeAccount

SCOPES = "https://www.googleapis.com/auth/analytics.readonly openid email"
ADMIN_URL = "https://analyticsadmin.googleapis.com/v1beta/accountSummaries"
DATA_URL = "https://analyticsdata.googleapis.com/v1beta/properties/{id}:{method}"
PERIODS = (7, 28, 90)
CACHE_SECONDS = 600
# Visits that came from AI assistants and answer engines (session source contains one of these).
AI_SOURCES = (r"chatgpt|openai|perplexity|gemini\.google|bard\.google|copilot|claude\.ai|anthropic|"
              r"you\.com|deepseek|meta\.ai|grok|phind|poe\.com")
BLOG_PATHS = r"blog|/\d{4}/\d{2}/"


class AnalyticsError(RuntimeError):
    """User-facing failure talking to Google Analytics."""


def auth_url(settings: Settings, redirect: str, state: str) -> str:
    return AUTH_URL + "?" + urlencode({
        "client_id": settings.youtube_oauth_client_id, "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPES, "access_type": "offline", "prompt": "consent", "state": state})


def property_id(value: str | None) -> str | None:
    """'properties/321192464' or '321192464' -> '321192464'; anything else -> None."""
    found = re.fullmatch(r"(?:properties/)?(\d{4,15})", (value or "").strip())
    return found.group(1) if found else None


class AnalyticsAccount(YouTubeAccount):
    """The project's Google sign-in for Analytics plus the property chosen for reports."""

    def status(self) -> dict[str, Any]:
        return {**super().status(), "property_id": self._data.get("property_id"),
                "property_name": self._data.get("property_name")}

    def save(self, refresh_token: str, email: str | None) -> None:
        keep = {k: self._data[k] for k in ("property_id", "property_name") if self._data.get(k)}
        super().save(refresh_token, email)  # reconnecting (e.g. another Google account) keeps the chosen property
        if keep:
            self._data.update(keep)
            self._write()

    def choose(self, prop: str, name: str | None) -> None:
        self._data.update({"property_id": prop, "property_name": name})
        self._write()


def _google_error(r: httpx.Response) -> str:
    try:
        err = r.json().get("error") or {}
    except ValueError:
        err = {}
    message = err.get("message") if isinstance(err, dict) else str(err)
    return (message or f"HTTP {r.status_code}")[:400]


class AnalyticsClient:
    """Read-only calls to the Analytics Admin and Data APIs with a project's refresh token."""

    def __init__(self, settings: Settings, refresh_token: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self.refresh_token = refresh_token
        self.transport = transport
        self._token: tuple[float, str] | None = None

    def _access_token(self, client: httpx.Client) -> str:
        if self._token and self._token[0] > time.monotonic():
            return self._token[1]
        r = client.post(TOKEN_URL, data={
            "client_id": self.settings.youtube_oauth_client_id, "client_secret": self.settings.youtube_oauth_client_secret,
            "refresh_token": self.refresh_token, "grant_type": "refresh_token"})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or not body.get("access_token"):
            if body.get("error") == "invalid_grant":
                raise AnalyticsError("Google no longer accepts this sign-in. Connect Google Analytics again.")
            raise AnalyticsError(f"Google refused the sign-in: {body.get('error_description') or body.get('error') or r.status_code}")
        self._token = (time.monotonic() + int(body.get("expires_in", 3600)) - 60, body["access_token"])
        return body["access_token"]

    def _call(self, method: str, url: str, body: dict | None = None) -> dict:
        try:
            with httpx.Client(transport=self.transport, timeout=60) as client:
                headers = {"Authorization": f"Bearer {self._access_token(client)}"}
                r = client.request(method, url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise AnalyticsError(f"Couldn't reach Google Analytics ({type(exc).__name__}).") from exc
        if r.status_code != 200:
            raise AnalyticsError(f"Google Analytics: {_google_error(r)}")
        return r.json()

    def properties(self) -> list[dict[str, str]]:
        """Every GA4 property the signed-in Google account can read."""
        out: list[dict[str, str]] = []
        token = ""
        for _ in range(20):
            data = self._call("GET", ADMIN_URL + "?" + urlencode({"pageSize": 200, **({"pageToken": token} if token else {})}))
            for account in data.get("accountSummaries", []):
                for prop in account.get("propertySummaries", []):
                    pid = property_id(prop.get("property"))
                    if pid:
                        out.append({"id": pid, "name": prop.get("displayName") or pid,
                                    "account": account.get("displayName") or ""})
            token = data.get("nextPageToken") or ""
            if not token:
                break
        return out

    def report(self, prop: str, days: int) -> dict[str, Any]:
        if days not in PERIODS:
            raise AnalyticsError(f"Choose one of {', '.join(map(str, PERIODS))} days.")
        now = {"startDate": f"{days}daysAgo", "endDate": "yesterday"}
        before = {"startDate": f"{days * 2}daysAgo", "endDate": f"{days + 1}daysAgo"}
        metric = lambda *names: [{"name": n} for n in names]  # noqa: E731
        by = lambda name: [{"metric": {"metricName": name}, "desc": True}]  # noqa: E731
        regex = lambda dim, value: {"filter": {"fieldName": dim, "stringFilter": {  # noqa: E731
            "matchType": "PARTIAL_REGEXP", "value": value, "caseSensitive": False}}}
        requests = [
            {"dateRanges": [now, before], "metrics": metric("activeUsers", "sessions", "screenPageViews", "keyEvents",
                                                             "engagementRate")},
            {"dateRanges": [now], "dimensions": [{"name": "pagePath"}, {"name": "pageTitle"}],
             "metrics": metric("screenPageViews", "activeUsers", "keyEvents"), "orderBys": by("screenPageViews"), "limit": 25},
            {"dateRanges": [now], "dimensions": [{"name": "sessionSourceMedium"}],
             "metrics": metric("sessions", "activeUsers", "keyEvents"), "orderBys": by("sessions"), "limit": 15},
            {"dateRanges": [now], "dimensions": [{"name": "sessionSource"}], "dimensionFilter": regex("sessionSource", AI_SOURCES),
             "metrics": metric("sessions", "keyEvents"), "orderBys": by("sessions"), "limit": 15},
            {"dateRanges": [now], "dimensions": [{"name": "eventName"}], "metrics": metric("keyEvents"),
             "orderBys": by("keyEvents"), "limit": 15},
        ]
        batch = self._call("POST", DATA_URL.format(id=prop, method="batchRunReports"), {"requests": requests})
        reports = batch.get("reports") or [{}] * len(requests)
        blogs = self._call("POST", DATA_URL.format(id=prop, method="runReport"), {
            "dateRanges": [now], "dimensions": [{"name": "pagePath"}, {"name": "pageTitle"}],
            "dimensionFilter": regex("pagePath", BLOG_PATHS), "metrics": metric("screenPageViews", "activeUsers", "keyEvents"),
            "orderBys": by("screenPageViews"), "limit": 25})
        return {
            "days": days, "totals": _totals(reports[0]), "pages": _rows(reports[1]), "sources": _rows(reports[2]),
            "ai": _rows(reports[3]), "key_events": [r for r in _rows(reports[4]) if r.get("keyEvents")],
            "blogs": _rows(blogs),
        }


def _number(value: str) -> float | int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return int(number) if number.is_integer() else round(number, 4)


def _rows(report: dict) -> list[dict[str, Any]]:
    dims = [h["name"] for h in report.get("dimensionHeaders", [])]
    mets = [h["name"] for h in report.get("metricHeaders", [])]
    out = []
    for row in report.get("rows", []):
        item: dict[str, Any] = {d: v.get("value", "") for d, v in zip(dims, row.get("dimensionValues", []))}
        item.update({m: _number(v.get("value")) for m, v in zip(mets, row.get("metricValues", []))})
        out.append(item)
    return out


def _totals(report: dict) -> dict[str, dict[str, Any]]:
    """{'now': {...}, 'before': {...}} from a report with two date ranges and no dimensions."""
    out: dict[str, dict[str, Any]] = {"now": {}, "before": {}}
    for row in _rows(report):
        key = "before" if row.pop("dateRange", "") == "date_range_1" else "now"
        out[key] = row
    return out


class ReportCache:
    """Recent reports per (project, property, days): GA quotas are per property, the page is opened often."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[tuple[str, str, int], tuple[float, dict]] = {}

    def get(self, key: tuple[str, str, int]) -> dict | None:
        with self._lock:
            item = self._items.get(key)
        return item[1] if item and time.monotonic() - item[0] < CACHE_SECONDS else None

    def put(self, key: tuple[str, str, int], value: dict) -> None:
        with self._lock:
            self._items[key] = (time.monotonic(), value)

    def drop(self, project: str) -> None:
        with self._lock:
            self._items = {k: v for k, v in self._items.items() if k[0] != project}
