"""Site audit: crawl, checks, scores, generators and the private-network guard (offline, fake website)."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from seo_connect.config import Settings
from seo_connect.siteaudit import AuditError, audit_site, check_public, llms_txt
from server import create_app

PUBLIC = lambda host: ["93.184.216.34"]  # noqa: E731  every fake host resolves to a public address

CLINIC = {"@context": "https://schema.org", "@type": "MedicalClinic", "name": "Demo IVF", "telephone": "+91 1800 000",
          "address": {"@type": "PostalAddress", "addressLocality": "Jaipur"}, "sameAs": ["https://www.youtube.com/@demo"],
          "potentialAction": {"@type": "ReserveAction", "target": "https://demo-ivf.example/book-appointment"}}
LONG = " ".join(["Detailed patient information about fertility treatment."] * 120)

HOME = f"""<!doctype html><html lang="en-IN"><head>
<title>IVF Treatment in Jaipur | Demo IVF Fertility Centre</title>
<meta name="description" content="Demo IVF offers IVF, IUI and fertility preservation in Jaipur with experienced doctors and clear costs.">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta property="og:title" content="Demo IVF"><meta property="og:image" content="https://demo-ivf.example/logo.png">
<link rel="canonical" href="https://demo-ivf.example/">
<script type="application/ld+json">{json.dumps(CLINIC)}</script></head><body>
<h1>IVF treatment in Jaipur</h1><p>{LONG}</p><h2>How long does IVF take?</h2><p>About 4 to 6 weeks.</p>
<p>Medically reviewed by Dr. Asha Rao. Source: <a href="https://www.who.int/infertility">WHO</a></p>
<a href="/book-appointment">Book appointment</a> <a href="tel:+911800000">Call us</a>
<a href="/thin">Thin page</a> <a href="/gone">Old page</a> <img src="/a.jpg" alt="Clinic"></body></html>"""
THIN = """<html><head><title>Hi</title></head><body><h1>A</h1><h1>B</h1><p>Short.</p><img src="/b.jpg"></body></html>"""
BOOK = f"""<html lang="en"><head><title>Book an IVF consultation | Demo IVF Fertility</title>
<meta name="viewport" content="width=device-width"><link rel="canonical" href="https://demo-ivf.example/book-appointment">
</head><body><h1>Book</h1><form></form><p>{LONG}</p></body></html>"""
ROBOTS = "User-agent: *\nAllow: /\n\nUser-agent: PerplexityBot\nDisallow: /\n\nSitemap: https://demo-ivf.example/sitemap.xml\n"
SITEMAP = ("<?xml version='1.0'?><urlset><url><loc>https://demo-ivf.example/</loc></url>"
           "<url><loc>https://demo-ivf.example/book-appointment</loc></url></urlset>")


def site(request: httpx.Request) -> httpx.Response:
    html = {"content-type": "text/html; charset=utf-8"}
    routes = {"/": (200, HOME, html), "/thin": (200, THIN, html), "/book-appointment": (200, BOOK, html),
              "/robots.txt": (200, ROBOTS, {"content-type": "text/plain"}),
              "/sitemap.xml": (200, SITEMAP, {"content-type": "application/xml"})}
    if request.url.host == "demo-ivf.example" and request.url.path == "/old":
        return httpx.Response(301, headers={"location": "https://demo-ivf.example/"})
    status, body, headers = routes.get(request.url.path, (404, "<html><title>Not found</title></html>", html))
    return httpx.Response(status, text=body, headers=headers)


def run(**kw):
    return asyncio.run(audit_site("demo-ivf.example", 20, transport=httpx.MockTransport(site), resolve=PUBLIC, **kw))


def test_scores_and_findings():
    out = run()
    checks = {c["id"]: c for c in out["checks"]}
    assert out["site"] == "https://demo-ivf.example" and out["pages_crawled"] == 4  # home, thin, book, gone(404)
    assert all(0 <= out["scores"][a]["score"] <= 100 for a in ("seo", "geo", "aeo"))
    assert checks["status"]["status"] != "pass" and "https://demo-ivf.example/gone" in checks["status"]["urls"]
    assert checks["broken_links"]["urls"] == ["https://demo-ivf.example/gone"]
    assert "https://demo-ivf.example/thin" in checks["h1"]["urls"]
    assert checks["ai_search_access"]["status"] != "pass" and "PerplexityBot" in checks["ai_search_access"]["detail"]
    assert checks["clinic_schema"]["area"] == "aeo" and checks["aeo_questions"]["area"] == "aeo"
    assert "opening hours" in checks["clinic_schema"]["detail"] and "map coordinates" in checks["clinic_schema"]["detail"]
    # AEO: the booking page has no question headings; the home page answers its question in 5 words (too short)
    assert checks["aeo_questions"]["urls"] == ["https://demo-ivf.example/book-appointment"]
    assert checks["aeo_answer_first"]["status"] == "fail" and checks["aeo_faq_schema"]["status"] == "fail"
    assert "aeo" in out["scores"] and "agent" not in out["scores"]
    assert checks["llms_txt"]["status"] == "fail" and checks["sitemap"]["status"] == "pass"
    assert checks["cwv"]["status"] == "na"  # no PageSpeed key: skipped, not failed
    perplexity = next(b for b in out["bots"] if b["agent"] == "PerplexityBot")
    assert perplexity["allowed"] is False and perplexity["named"] is True


def test_generators_and_prefill():
    out = run()
    assert out["llms_txt"].startswith("# ") and "https://demo-ivf.example/book-appointment" in out["llms_txt"]
    assert "User-agent: OAI-SearchBot\nAllow: /" in out["robots_snippet"]
    assert out["prefill"]["telephone"] == "+911800000" and out["prefill"]["logo"].endswith("logo.png")
    assert "Demo IVF Fertility Centre" in out["prefill"]["name"]
    assert "No pages" not in llms_txt("X", "Y", [])


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data",
                                 "http://[::1]/", "ftp://example.com/", "http://example.com:8080/"])
def test_private_and_odd_addresses_are_refused(url):
    with pytest.raises(AuditError):
        check_public(url, lambda host: [host.strip("[]")] if host[0].isdigit() or ":" in host else ["93.184.216.34"])


def test_redirect_into_private_network_is_not_followed():
    def evil(request):
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
    resolve = lambda host: ["169.254.169.254"] if host.startswith("169.") else ["93.184.216.34"]  # noqa: E731
    with pytest.raises(AuditError):
        asyncio.run(audit_site("https://evil.example/", 5, transport=httpx.MockTransport(evil), resolve=resolve))


def test_api_runs_saves_and_lists_audits(tmp_path):
    app = create_app(Settings(), require_login=False, transport=httpx.MockTransport(site), audits_dir=tmp_path,
                     audit_resolve=PUBLIC, allowed_hosts=["testserver"])
    client = TestClient(app)
    res = client.post("/api/audit", json={"url": "https://demo-ivf.example", "max_pages": 10})
    assert res.status_code == 200, res.text
    audit_id = res.json()["id"]
    assert (tmp_path / f"{audit_id}.json").is_file()
    assert client.get("/api/audits").json()["items"][0]["id"] == audit_id
    assert client.get(f"/api/audits/{audit_id}").json()["site"] == "https://demo-ivf.example"
    assert client.post("/api/audit", json={"url": "http://127.0.0.1", "max_pages": 5}).status_code == 400
    assert client.delete(f"/api/audits/{audit_id}").status_code == 204
    assert client.get(f"/api/audits/{audit_id}").status_code == 404


def test_social_profiles_skip_share_buttons_and_posts():
    from seo_connect.siteaudit import _profiles
    urls = ["https://twitter.com/share?url=/blog/x", "https://www.facebook.com/sharer/sharer.php?u=x",
            "https://www.facebook.com/IndiraIVF", "https://m.facebook.com/IndiraIVF/", "https://www.youtube.com/watch?v=abc",
            "https://www.youtube.com/@IndiraIVF", "https://www.instagram.com/p/xyz/", "https://www.instagram.com/indiraivf/",
            "https://www.linkedin.com/company/indira-ivf/"]
    assert _profiles(urls) == ["https://www.facebook.com/IndiraIVF", "https://www.instagram.com/indiraivf",
                               "https://www.linkedin.com/company/indira-ivf", "https://www.youtube.com/@IndiraIVF"]


def test_aeo_reads_questions_and_answer_length():
    from seo_connect.siteaudit import Fetched, parse_page
    answer = " ".join(["IVF usually takes four to six weeks from the first injection to the pregnancy test."] * 3)
    html = (f"<html><body><main><h2>What is the IVF process</h2><p>{answer}</p>"
            "<h3>Is IVF painful?</h3><p>Not much.</p><ol><li>Tests</li><li>Stimulation</li></ol></main></body></html>")
    page = parse_page(Fetched(url="https://x.example/", final_url="https://x.example/", status=200, text=html,
                              headers={}, seconds=0.1, redirects=0), "x.example")
    assert page["question_headings"] == 2  # "What is ..." counts without a question mark
    assert page["concise_answers"] == 1 and page["lists_tables"] == 1
