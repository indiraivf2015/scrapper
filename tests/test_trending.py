"""Trending now: Google RSS parsing, one failing source not hiding the others, dummy shape."""
import asyncio
from dataclasses import replace

import httpx

from seo_connect import trending
from seo_connect.config import Settings

RSS = """<rss xmlns:ht="https://trends.google.com/trending/rss" version="2.0"><channel>
<item><title>ind vs aus</title><ht:approx_traffic>500+</ht:approx_traffic><pubDate>Fri, 11 Dec 2026</pubDate>
<ht:news_item><ht:news_item_title>Preview</ht:news_item_title><ht:news_item_url>https://x/y</ht:news_item_url>
<ht:news_item_source>NDTV</ht:news_item_source></ht:news_item></item></channel></rss>"""


def _settings() -> Settings:
    return replace(Settings.from_env("does-not-exist.env"), youtube_api_key=None)


def test_google_parsed_and_other_sources_fail_softly():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=RSS) if "trends.google" in str(request.url) else httpx.Response(403)

    out = asyncio.run(trending.trending_now(_settings(), "IN", transport=httpx.MockTransport(handler)))
    assert out["google"][0]["title"] == "ind vs aus"
    assert out["google"][0]["news"][0]["source"] == "NDTV"
    assert out["reddit"] == [] and any("Reddit" in n for n in out["notes"])


def test_dummy_has_all_three_lists():
    d = trending.dummy_trending("IN")
    assert d["google"] and d["youtube"] and d["reddit"] and d["source"] == "dummy"

