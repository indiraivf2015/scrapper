"""What is trending right now, on any topic (not limited to healthcare), for spotting topical hooks.

Three best-effort sources, each of which may fail on its own without losing the others:
- Google Trends "trending now" daily RSS (public, no key): searches that are spiking, with news links.
- YouTube most-popular videos (needs YOUTUBE_API_KEY).
- Reddit hot posts of r/<country subreddit> (public JSON; Reddit sometimes blocks anonymous clients).
"""

from __future__ import annotations

import datetime
import hashlib
import random
import time as clock
import xml.etree.ElementTree as ET
from typing import Any

import httpx

from .config import Settings

CACHE_SECONDS = 15 * 60
_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"}
SUBREDDITS = {"IN": "india", "US": "popular", "GB": "unitedkingdom"}


def _geo(value: str | None) -> str:
    value = (value or "IN").strip().upper()
    return value if len(value) == 2 and value.isalpha() else "IN"


async def _google(client: httpx.AsyncClient, geo: str) -> list[dict[str, Any]]:
    res = await client.get("https://trends.google.com/trending/rss", params={"geo": geo})
    res.raise_for_status()
    def child(node: ET.Element, name: str) -> str:  # namespace-agnostic: ht:approx_traffic, ht:news_item...
        for c in node:
            if c.tag.rsplit("}", 1)[-1] == name:
                return (c.text or "").strip()
        return ""

    out = []
    for item in ET.fromstring(res.text).iter("item"):
        news = [{"title": child(n, "news_item_title"), "url": child(n, "news_item_url"),
                 "source": child(n, "news_item_source")}
                for n in item if n.tag.rsplit("}", 1)[-1] == "news_item"][:3]
        out.append({"title": child(item, "title"), "traffic": child(item, "approx_traffic"),
                    "started": child(item, "pubDate"), "news": news})
    return [r for r in out if r["title"]][:25]


async def _youtube(client: httpx.AsyncClient, geo: str, key: str) -> list[dict[str, Any]]:
    res = await client.get("https://www.googleapis.com/youtube/v3/videos", params={
        "part": "snippet,statistics", "chart": "mostPopular", "regionCode": geo, "maxResults": 25, "key": key})
    res.raise_for_status()
    return [{"title": v["snippet"]["title"], "channel": v["snippet"].get("channelTitle", ""),
             "views": int(v.get("statistics", {}).get("viewCount") or 0),
             "url": f"https://www.youtube.com/watch?v={v['id']}"} for v in res.json().get("items", [])]


async def _reddit(client: httpx.AsyncClient, geo: str) -> list[dict[str, Any]]:
    sub = SUBREDDITS.get(geo, "popular")
    res = await client.get(f"https://www.reddit.com/r/{sub}/hot.json", params={"limit": 25})
    res.raise_for_status()
    return [{"title": c["data"]["title"], "subreddit": c["data"]["subreddit"], "score": c["data"]["score"],
             "comments": c["data"]["num_comments"], "url": "https://www.reddit.com" + c["data"]["permalink"]}
            for c in res.json()["data"]["children"] if not c["data"].get("stickied")]


async def trending_now(settings: Settings, geo: str | None = "IN", *,
                       transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    geo = _geo(geo)
    key = (geo, "yt" if settings.youtube_api_key else "")
    hit = _CACHE.get(key)
    if transport is None and hit and clock.time() - hit[0] < CACHE_SECONDS:
        return {**hit[1], "cached": True}
    notes: list[str] = []
    result: dict[str, Any] = {"geo": geo, "google": [], "youtube": [], "reddit": [], "notes": notes,
                              "source": "live", "fetched_at": int(clock.time()), "cached": False}
    async with httpx.AsyncClient(headers=_UA, timeout=15, follow_redirects=True, transport=transport) as client:
        jobs = {"google": _google(client, geo), "reddit": _reddit(client, geo)}
        if settings.youtube_api_key:
            jobs["youtube"] = _youtube(client, geo, settings.youtube_api_key)
        else:
            notes.append("YouTube trending needs YOUTUBE_API_KEY in .env.")
        for name, job in jobs.items():
            try:
                result[name] = await job
            except Exception as exc:  # noqa: BLE001 - one source failing must not hide the others
                notes.append(f"{name.title()} trending is unavailable right now ({type(exc).__name__}).")
    if transport is None and (result["google"] or result["youtube"] or result["reddit"]):
        _CACHE[key] = (clock.time(), result)
    return result


_DUMMY_TOPICS = [
    ("India vs Australia", "cricket"), ("IPL auction 2027", "cricket"), ("Pushpa 3 release date", "movies"),
    ("Delhi air quality today", "weather"), ("Gold price today", "business"), ("Sensex today", "business"),
    ("iPhone 18 launch", "tech"), ("Bigg Boss finale", "tv"), ("Winter session of Parliament", "politics"),
    ("Udaipur Shilpgram Utsav", "events"), ("Gangaur festival date", "festival"), ("Chatgpt new update", "tech"),
    ("Vande Bharat new route", "travel"), ("Pro Kabaddi league", "sports"), ("Diwali offers", "shopping"),
    ("Smriti Mandhana", "sports"), ("Board exam date sheet", "education"), ("UPI new rules", "finance"),
    ("Mumbai metro line 3", "travel"), ("World Cup qualifiers", "sports"), ("Cold wave alert Rajasthan", "weather"),
    ("Samsung Galaxy S27", "tech"), ("Netflix new series", "tv"), ("Instagram new feature", "social"),
    ("Healthy winter recipes", "lifestyle"),
]


def dummy_trending(geo: str | None = "IN") -> dict[str, Any]:
    """Made-up, repeatable trending lists on mixed topics, for --dummy-data demos."""
    geo = _geo(geo)
    today = datetime.date.today()
    rng = random.Random(int(hashlib.sha256(f"{geo}{today}".encode()).hexdigest(), 16))
    topics = rng.sample(_DUMMY_TOPICS, len(_DUMMY_TOPICS))
    traffic = ["2M+", "1M+", "500K+", "200K+", "100K+", "50K+", "20K+", "10K+"]
    google = [{"title": t, "category": c, "traffic": traffic[min(i // 3, len(traffic) - 1)],
               "started": today.strftime("%a, %d %b %Y") + f" {rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}",
               "news": [{"title": f"{t}: what we know so far", "url": "https://example.com/news", "source": "Sample News"}]}
              for i, (t, c) in enumerate(topics[:20])]
    youtube = [{"title": f"{t} | Full highlights", "channel": f"{c.title()} Daily", "views": rng.randint(200_000, 9_000_000),
                "url": "https://www.youtube.com/"} for t, c in topics[:12]]
    reddit = [{"title": f"Discussion: {t}", "subreddit": "india", "score": rng.randint(300, 12000),
               "comments": rng.randint(40, 1800), "url": "https://www.reddit.com/r/india/"} for t, _ in topics[8:20]]
    return {"geo": geo, "google": google, "youtube": youtube, "reddit": reddit,
            "notes": ["DUMMY DATA for local testing. These are made-up topics."], "source": "dummy",
            "fetched_at": int(clock.time()), "cached": False}
