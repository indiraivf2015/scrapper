"""Google Analytics 4: property ids, report parsing, and the read-only API calls (Google faked)."""

import json

import httpx

from seo_connect import analytics as ga
from seo_connect.config import Settings


def _settings() -> Settings:
    return Settings(youtube_oauth_client_id="cid", youtube_oauth_client_secret="secret")


def test_property_id():
    assert ga.property_id("properties/321192464") == "321192464"
    assert ga.property_id(" 520030162 ") == "520030162"
    assert ga.property_id("UA-1234-1") is None
    assert ga.property_id("../x") is None


def test_rows_and_totals():
    totals = {"dimensionHeaders": [{"name": "dateRange"}], "metricHeaders": [{"name": "activeUsers"}, {"name": "engagementRate"}],
              "rows": [{"dimensionValues": [{"value": "date_range_0"}], "metricValues": [{"value": "120"}, {"value": "0.61234"}]},
                       {"dimensionValues": [{"value": "date_range_1"}], "metricValues": [{"value": "100"}, {"value": "0.5"}]}]}
    assert ga._totals(totals) == {"now": {"activeUsers": 120, "engagementRate": 0.6123},
                                  "before": {"activeUsers": 100, "engagementRate": 0.5}}


def test_client_lists_properties_and_reads_report():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3600})
        assert request.headers["Authorization"] == "Bearer at"
        if request.url.path.endswith("accountSummaries"):
            return httpx.Response(200, json={"accountSummaries": [{"displayName": "Abha Surgy", "propertySummaries": [
                {"property": "properties/321192464", "displayName": "Abha Surgy - GA4"}]}]})
        body = json.loads(request.content)
        page = {"dimensionHeaders": [{"name": "pagePath"}], "metricHeaders": [{"name": "screenPageViews"}],
                "rows": [{"dimensionValues": [{"value": "/blog/ivf-cost"}], "metricValues": [{"value": "42"}]}]}
        if request.url.path.endswith(":batchRunReports"):
            assert len(body["requests"]) == 5
            return httpx.Response(200, json={"reports": [{}, page, {}, {}, {}]})
        assert body["dimensionFilter"]["filter"]["fieldName"] == "pagePath"
        return httpx.Response(200, json=page)

    client = ga.AnalyticsClient(_settings(), "rt", transport=httpx.MockTransport(handler))
    assert client.properties() == [{"id": "321192464", "name": "Abha Surgy - GA4", "account": "Abha Surgy"}]
    report = client.report("321192464", 28)
    assert report["pages"] == report["blogs"] == [{"pagePath": "/blog/ivf-cost", "screenPageViews": 42}]
    assert sum(1 for c in calls if c[1] == "/token") == 1  # the access token is reused


def test_api_error_is_readable():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at"})
        return httpx.Response(403, json={"error": {"message": "Google Analytics Data API has not been used in project 1"}})

    client = ga.AnalyticsClient(_settings(), "rt", transport=httpx.MockTransport(handler))
    try:
        client.report("1234", 7)
    except ga.AnalyticsError as exc:
        assert "has not been used" in str(exc)
    else:
        raise AssertionError("expected AnalyticsError")


def test_account_keeps_property_on_reconnect():
    account = ga.AnalyticsAccount(None)
    account.save("rt1", "a@example.com")
    account.choose("321192464", "Abha Surgy - GA4")
    account.save("rt2", "b@example.com")
    assert account.status()["property_id"] == "321192464" and account.refresh_token == "rt2"
