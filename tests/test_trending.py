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


def test_dummy_has_every_list():
    d = trending.dummy_trending("IN")
    assert d["google"] and d["youtube"] and d["reddit"] and d["x"] and d["source"] == "dummy"



X_PAGE = """<nav><a href="/india/23/">23h</a><a href="/india/">Now</a></nav>
<table><tr><td>1</td><td><a class="string" href="/india/trend/%23VijaySankalpSammelan/">#VijaySankalpSammelan</a>
 <div class="desc">trending position</div></td><td><a href="/india/trend/%23VijaySankalpSammelan/">View details</a></td></tr>
<tr><td>2</td><td><a href="/india/trend/WhatsApp/">WhatsApp</a><div><span>301.5K</span> tweets</div></td></tr>
<tr><td>3</td><td><a href="https://getdaytrends.com/india/trend/Rohit%20Sharma/">Rohit Sharma &amp; co</a></td></tr></table>
<aside><a href="/india/trend/WhatsApp/">WhatsApp</a><a href="/united-states/trend/miami/">miami</a></aside>"""


def test_x_trends_parsed_in_order_with_counts():
    got = trending.parse_x_trends(X_PAGE, "india")
    assert [g["title"] for g in got] == ["#VijaySankalpSammelan", "WhatsApp", "Rohit Sharma & co"]
    assert [g["tweets"] for g in got] == ["", "301.5K", ""]
    assert got[0]["url"] == "https://x.com/search?q=%23VijaySankalpSammelan"


def test_x_trends_reach_the_result_and_fail_softly():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "getdaytrends.com":
            return httpx.Response(200, text=X_PAGE)
        return httpx.Response(403)

    out = asyncio.run(trending.trending_now(_settings(), "IN", transport=httpx.MockTransport(handler)))
    assert [x["title"] for x in out["x"]][:2] == ["#VijaySankalpSammelan", "WhatsApp"]

    blocked = asyncio.run(trending.trending_now(_settings(), "IN", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text="<html>Zscaler</html>") if r.url.host == "getdaytrends.com" else httpx.Response(403))))
    assert blocked["x"] == [] and any("X (Twitter)" in n for n in blocked["notes"])
