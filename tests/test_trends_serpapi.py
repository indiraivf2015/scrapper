"""Google Trends when trends.google.com is blocked: clear message, or SerpApi's Trends API with a key (offline)."""

import asyncio

import httpx
import pytest

from seo_connect.trends import TrendsBlocked, google_trends

ZSCALER_PAGE = "<html><head><meta name='description' content='Zscaler makes the internet safe'></head></html>"


def handler_factory(seen):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "trends.google.com":
            return httpx.Response(403, text=ZSCALER_PAGE, headers={"server": "Zscaler/6.2"})
        assert request.url.host == "serpapi.com"
        p = request.url.params
        assert p["engine"] == "google_trends" and p["api_key"] == "k" and p["geo"] == "IN-DL"
        kind, q = p["data_type"], p["q"]
        if kind == "TIMESERIES":
            return httpx.Response(200, json={"interest_over_time": {"timeline_data": [
                {"date": "Jan 2026", "values": [{"query": "ivf", "extracted_value": 40}, {"query": "iui", "extracted_value": 10}]},
                {"date": "Feb 2026", "values": [{"query": "iui", "extracted_value": 12}, {"query": "ivf", "extracted_value": 80}]},
            ]}})
        if kind == "GEO_MAP":
            return httpx.Response(200, json={"compared_breakdown_by_region": [
                {"location": "New Delhi", "values": [{"query": "ivf", "extracted_value": 100}, {"query": "iui", "extracted_value": 20}]},
                {"location": "Nowhere", "values": [{"query": "ivf", "extracted_value": 0}, {"query": "iui", "extracted_value": 0}]},
            ]})
        if kind == "GEO_MAP_0":
            return httpx.Response(200, json={"interest_by_region": [{"location": "New Delhi", "extracted_value": 100}]})
        if kind == "RELATED_QUERIES":
            if q == "iui":
                return httpx.Response(200, json={"error": "Google Trends hasn't returned any results for this query."})
            return httpx.Response(200, json={"related_queries": {
                "rising": [{"query": "ivf cost delhi", "value": "+250%"}], "top": [{"query": "ivf centre", "value": "100"}]}})
        raise AssertionError(kind)
    return handler


def test_blocked_without_key_says_it_is_the_company_filter():
    with pytest.raises(TrendsBlocked, match="Zscaler"):
        asyncio.run(google_trends(["ivf"], "Delhi", transport=httpx.MockTransport(handler_factory([]))))


def test_blocked_with_key_uses_serpapi_in_the_same_shape():
    seen = []
    out = asyncio.run(google_trends(["ivf", "iui"], "Delhi", transport=httpx.MockTransport(handler_factory(seen)),
                                    serpapi_key="k"))
    assert out["source"] == "Google Trends via SerpApi"
    assert out["points"] == [{"time": "Jan 2026", "values": [40, 10]}, {"time": "Feb 2026", "values": [80, 12]}]
    assert out["summary"][0]["direction"] == "rising"
    assert out["by_region"] == [{"region": "New Delhi", "values": [100, 20]}]  # all-zero regions dropped
    assert out["related"] == {"ivf": {"top": [{"query": "ivf centre", "value": "100"}],
                                      "rising": [{"query": "ivf cost delhi", "value": "+250%"}]}}
    assert all(r.headers["user-agent"].startswith("KeywordStudio") for r in seen if r.url.host == "serpapi.com")


def test_single_keyword_uses_interest_by_region():
    out = asyncio.run(google_trends(["ivf"], "Delhi", transport=httpx.MockTransport(handler_factory([])),
                                    serpapi_key="k"))
    assert out["by_region"] == [{"region": "New Delhi", "values": [100]}]


def test_serpapi_errors_are_readable():
    def handler(request):
        if request.url.host == "trends.google.com":
            return httpx.Response(403, text="forbidden")
        return httpx.Response(401, json={"error": "Invalid API key."})
    with pytest.raises(Exception, match="SerpApi Google Trends: Invalid API key"):
        asyncio.run(google_trends(["ivf"], None, transport=httpx.MockTransport(handler), serpapi_key="bad"))


def test_city_is_picked_out_of_its_state(monkeypatch):
    import asyncio
    from seo_connect import trends

    async def fake(keywords, state, timeframe, transport, serpapi_key, city):
        assert state == "West Bengal" and city == "Kolkata"
        return {"keywords": keywords, "state": state, "by_region": [
            {"region": "Siliguri", "values": [100]}, {"region": "Kolkata", "values": [87]}]}

    monkeypatch.setattr(trends, "_trends", fake)
    out = asyncio.run(trends.google_trends(["ivf"], "West Bengal", city="Kolkata"))
    assert out["city_rank"] == 2 and out["city_values"] == [87]
    assert trends._same_city("Bangalore", "Bengaluru") and not trends._same_city("Kolkata", "Howrah")


def test_stock_market_searches_are_dropped_from_related():
    from seo_connect.trends import _clean_related
    out = _clean_related({"ivf": {"rising": [{"query": "gaudium ivf ipo gmp"}, {"query": "ivf cost in kolkata"},
                                             {"query": "gaudium ivf share price"}], "top": [{"query": "ivf treatment"}]}})
    assert [q["query"] for q in out["ivf"]["rising"]] == ["ivf cost in kolkata"]
    assert out["ivf"]["top"] == [{"query": "ivf treatment"}]
