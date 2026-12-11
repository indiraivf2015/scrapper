"""Google Trends without an API key: interest over time, rising / top related searches, interest by region.

This uses the same JSON endpoints the trends.google.com page calls. It is unofficial: Google rate-limits
it (HTTP 429) and can change it without notice, so every failure becomes a readable TrendsError.
Values are relative (0-100, peak = 100 within the chosen place and period), not search counts.

When trends.google.com is blocked (a corporate web filter such as Zscaler answers HTTP 403) and a SerpApi key is
configured, the same data comes from SerpApi's official Google Trends API instead (about 1 credit per data type).
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
import re
import time as clock
from pathlib import Path
from typing import Any

import httpx

BASE = "https://trends.google.com"
TIMEFRAMES = {"day": "now 1-d", "week": "now 7-d", "month": "today 1-m", "quarter": "today 3-m",
              "year": "today 12-m", "5years": "today 5-y"}
STATE_CODES = {
    "Andaman and Nicobar Islands": "AN", "Andhra Pradesh": "AP", "Arunachal Pradesh": "AR", "Assam": "AS",
    "Bihar": "BR", "Chandigarh": "CH", "Chhattisgarh": "CT", "Delhi": "DL", "Goa": "GA", "Gujarat": "GJ",
    "Haryana": "HR", "Himachal Pradesh": "HP", "Jammu and Kashmir": "JK", "Jharkhand": "JH", "Karnataka": "KA",
    "Kerala": "KL", "Ladakh": "LA", "Lakshadweep": "LD", "Madhya Pradesh": "MP", "Maharashtra": "MH",
    "Manipur": "MN", "Meghalaya": "ML", "Mizoram": "MZ", "Nagaland": "NL", "Odisha": "OR", "Puducherry": "PY",
    "Punjab": "PB", "Rajasthan": "RJ", "Sikkim": "SK", "Tamil Nadu": "TN", "Telangana": "TG", "Tripura": "TR",
    "Uttar Pradesh": "UP", "Uttarakhand": "UT", "West Bengal": "WB",
}
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/130.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"}


CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "trends"
CACHE_SECONDS = 12 * 3600
CACHE_TABLE = None  # seo_connect.db.Table("cache"), set by the server when PostgreSQL is configured
RETRY_DELAYS = (5.0, 20.0)  # polite waits after HTTP 429, unless Google sends Retry-After


SERPAPI_URL = "https://serpapi.com/search.json"
SERPAPI_RELATED_MAX = 3  # related queries cost 1 SerpApi credit per keyword: only the first few


class TrendsError(RuntimeError):
    pass


class TrendsBlocked(TrendsError):
    """trends.google.com refused us (blocked network or Google's own block): worth trying SerpApi."""


def geo_code(state: str | None) -> str:
    return f"IN-{STATE_CODES[state]}" if state in STATE_CODES else "IN"


def _json(text: str) -> Any:
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise TrendsError("Google Trends returned an unexpected page (likely blocked or rate-limited).")
    return json.loads(text[start:])


async def _get(client: httpx.AsyncClient, path: str, params: dict[str, Any]) -> Any:
    for delay in (*RETRY_DELAYS, None):
        r = await client.get(f"{BASE}{path}", params=params)
        if r.status_code != 429:
            break
        if delay is None:
            raise TrendsError("Google Trends is rate-limiting requests right now. Wait a few minutes and try again.")
        retry_after = r.headers.get("Retry-After", "")
        await asyncio.sleep(min(float(retry_after), 60.0) if retry_after.isdigit() else delay)
    if "zscaler" in r.text[:20000].lower():
        raise TrendsBlocked("Google Trends is blocked by your company's network filter (Zscaler). "
                            "Ask IT to allow trends.google.com, or add SERPAPI_API_KEY to .env.")
    if r.status_code == 403:
        raise TrendsBlocked("Google Trends refused the request (HTTP 403).")
    if r.status_code >= 400:
        raise TrendsError(f"Google Trends returned HTTP {r.status_code}.")
    try:
        return _json(r.text)
    except TrendsError as exc:
        raise TrendsBlocked(str(exc)) from exc


async def _trends(keywords: list[str], state: str | None = None, timeframe: str = "year",
                        transport: httpx.AsyncBaseTransport | None = None,
                        serpapi_key: str | None = None, city: str | None = None) -> dict[str, Any]:
    """Up to 5 keywords compared in one place (India or one state) over one period."""
    keywords = [k.strip() for k in keywords if k.strip()][:5]
    if not keywords:
        raise TrendsError("Give at least one keyword.")
    geo, time = geo_code(state), TIMEFRAMES.get(timeframe, TIMEFRAMES["year"])
    # India can't be filtered below state level: a city runs for its state, broken down by city
    resolution = "CITY" if city else None
    cache_key = hashlib.sha256(json.dumps([keywords, geo, time] + ([resolution] if resolution else [])).encode()).hexdigest()[:20]
    cache = CACHE_DIR / f"{cache_key}.json"
    if transport is None and CACHE_TABLE is not None:
        hit = CACHE_TABLE.get_fresh(f"trends:{cache_key}", CACHE_SECONDS)
        if hit:
            return {**hit, "cached": True}
    elif transport is None and cache.is_file() and clock.time() - cache.stat().st_mtime < CACHE_SECONDS:
        return {**json.loads(cache.read_text(encoding="utf-8")), "cached": True}
    try:
        points, regions, related = await _direct(keywords, geo, time, transport, resolution)
        source = "Google Trends"
    except TrendsBlocked:
        if not serpapi_key:
            raise
        points, regions, related = await _serpapi(keywords, geo, time, serpapi_key, transport, resolution)
        source = "Google Trends via SerpApi"
    result = {"keywords": keywords, "geo": geo, "state": state, "timeframe": timeframe, "points": points,
              "summary": [_summary(k, [p["values"][i] for p in points if len(p["values"]) > i])
                          for i, k in enumerate(keywords)],
              "by_region": sorted(regions, key=lambda r: -max(r["values"]))[:25], "related": related,
              "source": source,
              "note": "Values are relative interest (100 = peak in this place and period), not search counts.",
              "fetched_at": int(clock.time())}
    if transport is None and points and CACHE_TABLE is not None:
        CACHE_TABLE.put(f"trends:{cache_key}", result)
    elif transport is None and points:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return {**result, "cached": False}


CITY_ALIASES = {"kolkata": {"calcutta"}, "mumbai": {"bombay"}, "chennai": {"madras"}, "bengaluru": {"bangalore"},
                "gurugram": {"gurgaon"}, "vadodara": {"baroda"}, "thiruvananthapuram": {"trivandrum"},
                "puducherry": {"pondicherry"}, "prayagraj": {"allahabad"}, "kochi": {"cochin"}, "mysuru": {"mysore"}}


# "Gaudium IVF IPO GMP", "share price", "Shree Ram Twistex IPO": company and stock-market searches that ride on a word
# in the keyword. They say nothing about what patients look for, so they never reach a plan or a brief.
_MARKET_NOISE = re.compile(r"\b(ipo|gmp|shares?|stocks?|nse|bse|sensex|nifty|listing|allotment|subscription status|"
                           r"price target|dividend|mutual funds?|demat|grey market|share price|market cap)\b", re.I)


def _clean_related(related: dict[str, Any]) -> dict[str, Any]:
    return {kw: {kind: [q for q in rows if not _MARKET_NOISE.search(str(q.get("query") or ""))]
                 for kind, rows in (lists or {}).items()}
            for kw, lists in (related or {}).items()}


def _same_city(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    return a == b or b in CITY_ALIASES.get(a, set()) or a in CITY_ALIASES.get(b, set())


async def google_trends(keywords: list[str], state: str | None = None, timeframe: str = "year",
                        transport: httpx.AsyncBaseTransport | None = None,
                        serpapi_key: str | None = None, city: str | None = None) -> dict[str, Any]:
    """Up to 5 keywords in India, one state, or one city (Google Trends filters India by state at most, so a city
    is shown as its state broken down by city, with that city's own row picked out)."""
    result = await _trends(keywords, state, timeframe, transport, serpapi_key, city)
    result = {**result, "related": _clean_related(result.get("related") or {})}
    if not city:
        return result
    rank = next((i for i, r in enumerate(result["by_region"]) if _same_city(city, r.get("region") or "")), None)
    return {**result, "city": city, "city_rank": None if rank is None else rank + 1,
            "city_values": None if rank is None else result["by_region"][rank]["values"]}


async def _direct(keywords: list[str], geo: str, time: str, transport, resolution: str | None = None) -> tuple[list, list, dict]:
    """The endpoints the trends.google.com page itself calls."""
    common = {"hl": "en-US", "tz": "-330"}
    async with httpx.AsyncClient(headers=_HEADERS, timeout=20, follow_redirects=True, transport=transport) as client:
        try:
            await client.get(f"{BASE}/trends/?geo={geo}")  # sets the NID cookie the API expects
            explore = await _get(client, "/trends/api/explore", {**common, "req": json.dumps({
                "comparisonItem": [{"keyword": k, "geo": geo, "time": time} for k in keywords],
                "category": 0, "property": ""})})
            widgets = {w["id"]: w for w in explore.get("widgets", [])}
            series = await _widget(client, widgets, "TIMESERIES", "/trends/api/widgetdata/multiline", common)
            if resolution and "GEO_MAP" in widgets:
                widgets["GEO_MAP"]["request"]["resolution"] = resolution
            by_region = await _widget(client, widgets, "GEO_MAP", "/trends/api/widgetdata/comparedgeo", common)
            related = {}
            for wid, w in widgets.items():
                if w.get("id", "").startswith("RELATED_QUERIES"):
                    kw = w.get("request", {}).get("restriction", {}).get("complexKeywordsRestriction", {}) \
                        .get("keyword", [{}])[0].get("value") or keywords[0]
                    related[kw] = await _related(client, w, common)
        except httpx.HTTPError as exc:
            raise TrendsError(f"Could not reach Google Trends ({exc.__class__.__name__}).") from exc

    timeline = (series or {}).get("default", {}).get("timelineData", [])
    points = [{"time": p.get("formattedAxisTime") or p.get("formattedTime"), "values": p.get("value", [])}
              for p in timeline]
    regions = [{"region": g.get("geoName"), "values": g.get("value", [])}
               for g in (by_region or {}).get("default", {}).get("geoMapData", []) if any(g.get("value", []))]
    return points, regions, related


async def _serpapi(keywords: list[str], geo: str, time: str, key: str, transport,
                   resolution: str | None = None) -> tuple[list, list, dict]:
    """The same three views from SerpApi's official Google Trends engine (an API call, not page scraping)."""
    from .http import API_USER_AGENT  # local import keeps trends.py importable on its own

    base = {"engine": "google_trends", "geo": geo, "date": time, "tz": "-330", "hl": "en", "api_key": key}

    async def call(client: httpx.AsyncClient, **params: str) -> dict[str, Any]:
        try:
            r = await client.get(SERPAPI_URL, params={**base, **params})
        except httpx.HTTPError as exc:
            raise TrendsError(f"Could not reach SerpApi for Google Trends ({exc.__class__.__name__}).") from exc
        try:
            data = r.json()
        except ValueError:
            data = {}
        error = str(data.get("error", ""))
        if "returned any results" in error:  # "Google Trends hasn't returned any results for this query."
            return {}
        if r.status_code >= 400 or error:
            raise TrendsError(f"SerpApi Google Trends: {error or f'HTTP {r.status_code}'}")
        return data

    def pick(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        return [{"query": x.get("query"), "value": x.get("value")} for x in rows or []][:20]

    async with httpx.AsyncClient(headers={"User-Agent": API_USER_AGENT}, timeout=40, transport=transport) as client:
        q = ",".join(keywords)
        series = await call(client, q=q, data_type="TIMESERIES")
        regions = []
        if len(keywords) == 1:
            geo_data = await call(client, q=q, data_type="GEO_MAP_0", **({"region": resolution} if resolution else {}))
            regions = [{"region": g.get("location"), "values": [g.get("extracted_value", 0)]}
                       for g in geo_data.get("interest_by_region", []) if g.get("extracted_value")]
        else:
            geo_data = await call(client, q=q, data_type="GEO_MAP", **({"region": resolution} if resolution else {}))
            for g in geo_data.get("compared_breakdown_by_region", []):
                by_query = {v.get("query"): v.get("extracted_value", 0) for v in g.get("values", [])}
                values = [by_query.get(k, 0) for k in keywords]
                if any(values):
                    regions.append({"region": g.get("location"), "values": values})
        related = {}
        for kw in keywords[:SERPAPI_RELATED_MAX]:
            rq = (await call(client, q=kw, data_type="RELATED_QUERIES")).get("related_queries", {})
            if rq.get("top") or rq.get("rising"):
                related[kw] = {"top": pick(rq.get("top")), "rising": pick(rq.get("rising"))}

    points = []
    for row in series.get("interest_over_time", {}).get("timeline_data", []):
        by_query = {v.get("query"): v.get("extracted_value", 0) for v in row.get("values", [])}
        points.append({"time": row.get("date"), "values": [by_query.get(k, 0) for k in keywords]})
    return points, regions, related


async def _widget(client, widgets, wid, path, common):
    w = widgets.get(wid)
    if not w:
        return None
    return await _get(client, path, {**common, "req": json.dumps(w["request"]), "token": w["token"]})


async def _related(client, widget, common) -> dict[str, list[dict[str, Any]]]:
    data = await _get(client, "/trends/api/widgetdata/relatedsearches",
                      {**common, "req": json.dumps(widget["request"]), "token": widget["token"]})
    lists = data.get("default", {}).get("rankedList", [])
    pick = lambda i: [{"query": q.get("query"), "value": q.get("formattedValue")}  # noqa: E731
                      for q in (lists[i].get("rankedKeyword", []) if len(lists) > i else [])][:20]
    return {"top": pick(0), "rising": pick(1)}


def _summary(keyword: str, values: list[int]) -> dict[str, Any]:
    if not values:
        return {"keyword": keyword, "direction": "no data"}
    third = max(1, len(values) // 3)
    early, late = sum(values[:third]) / third, sum(values[-third:]) / third
    change = (late - early) / early * 100 if early else (100.0 if late else 0.0)
    direction = "rising" if change > 15 else "falling" if change < -15 else "steady"
    return {"keyword": keyword, "average": round(sum(values) / len(values), 1), "peak": max(values),
            "change_pct": round(change, 1), "direction": direction}


_DUMMY_CITIES = ["Udaipur", "Jaipur", "Jodhpur", "Kota", "Ajmer", "Bikaner", "Alwar", "Bhilwara", "Sikar", "Chittorgarh"]
_DUMMY_POINTS = {"day": 24, "week": 28, "month": 30, "quarter": 13, "year": 52, "5years": 60}
_DUMMY_MODIFIERS = ["cost", "near me", "success rate", "best doctor", "price", "centre", "treatment", "reviews"]


def dummy_trends(keywords: list[str], state: str | None = None, timeframe: str = "year",
                 city: str | None = None) -> dict[str, Any]:
    """Made-up, repeatable Trends data in the same shape as google_trends(), for local demos with no network."""
    import math
    import random
    keywords = [k.strip() for k in keywords if k.strip()][:5]
    if not keywords:
        raise TrendsError("Give at least one keyword.")
    n = _DUMMY_POINTS.get(timeframe, 52)

    def rng(*parts: object) -> random.Random:
        return random.Random(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest())

    series = []
    for k in keywords:
        r = rng(k, state, timeframe)
        base, slope, phase = r.randint(35, 60), r.uniform(-0.2, 0.5), r.uniform(0, 6)
        series.append([max(0, min(100, round(base + slope * i + 12 * math.sin(i / 4 + phase) + r.uniform(-6, 6))))
                       for i in range(n)])
    peak = max(max(v) for v in series) or 1
    series = [[round(x * 100 / peak) for x in v] for v in series]
    today = datetime.date.today()
    step = {"day": 1 / 24, "week": 0.25, "month": 1, "quarter": 7, "year": 7, "5years": 30}.get(timeframe, 7)
    points = []
    for i in range(n):
        when = today - datetime.timedelta(days=round((n - 1 - i) * step))
        points.append({"time": when.strftime("%d %b %Y"), "values": [v[i] for v in series]})

    pool = _DUMMY_CITIES if state else sorted(STATE_CODES)[:25]
    regions = [{"region": place, "values": [max(1, round(v[-1] * rng(k, place).uniform(0.5, 1.0)))
                                             for k, v in zip(keywords, series)]} for place in pool]
    if state and city and not any(_same_city(city, r["region"]) for r in regions):
        regions.append({"region": city, "values": [round(v[-1] * 0.8) for v in series]})
    regions = sorted(regions, key=lambda r: -max(r["values"]))

    related = {}
    for k in keywords:
        r = rng("related", k)
        top = [{"query": f"{k} {m}", "value": str(r.randint(30, 100))} for m in _DUMMY_MODIFIERS[:6]]
        rising = [{"query": f"{k} {m}", "value": "Breakout" if i == 0 else f"+{r.randint(40, 900)}%"}
                  for i, m in enumerate(_DUMMY_MODIFIERS[2:7])]
        related[k] = {"top": sorted(top, key=lambda q: -int(q["value"])), "rising": rising}

    result = {"keywords": keywords, "geo": geo_code(state), "state": state, "timeframe": timeframe, "points": points,
              "summary": [_summary(k, v) for k, v in zip(keywords, series)], "by_region": regions[:25],
              "related": related, "source": "Dummy data (not Google Trends)",
              "note": "DUMMY DATA for local testing. Values are made up and repeatable.",
              "fetched_at": int(clock.time()), "cached": False}
    if not city:
        return result
    rank = next((i for i, r in enumerate(result["by_region"]) if _same_city(city, r["region"])), None)
    return {**result, "city": city, "city_rank": None if rank is None else rank + 1,
            "city_values": None if rank is None else result["by_region"][rank]["values"]}
