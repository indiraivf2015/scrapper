"""Site audit: technical SEO, AI-search readiness (GEO) and answer-engine readiness (AEO) for one website.

Crawls up to N pages of one site (same host only), reads robots.txt, sitemap.xml and llms.txt, and runs a set of
checks. Each check scores 0..1 and belongs to one area; an area's score is the weighted average of its checks
(checks that could not run are left out). Every failing check says which URLs are affected and how to fix it.

Safety: the server fetches URLs a signed-in user typed, so every request is limited to http(s) on ports 80/443,
to hosts that resolve to public addresses (no localhost, private or cloud-metadata ranges), redirects are followed
by hand and re-checked, and each response is capped in size and time.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

USER_AGENT = "SEOConnectAudit/1.0 (+site audit; respects robots.txt)"
MAX_BYTES = 2_000_000
PAGE_TIMEOUT = 20.0
MAX_REDIRECTS = 5
CONCURRENCY = 4
PSI_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

# AI crawlers and agents, by what they do. Blocking "search" bots keeps a site out of AI answers; blocking
# "training" bots only opts out of model training (Google-Extended does not affect Google AI Overviews).
AI_BOTS = [
    {"agent": "OAI-SearchBot", "owner": "OpenAI", "role": "search", "label": "ChatGPT search"},
    {"agent": "ChatGPT-User", "owner": "OpenAI", "role": "agent", "label": "ChatGPT browsing for a user"},
    {"agent": "GPTBot", "owner": "OpenAI", "role": "training", "label": "OpenAI training"},
    {"agent": "Claude-SearchBot", "owner": "Anthropic", "role": "search", "label": "Claude search"},
    {"agent": "Claude-User", "owner": "Anthropic", "role": "agent", "label": "Claude browsing for a user"},
    {"agent": "ClaudeBot", "owner": "Anthropic", "role": "training", "label": "Anthropic training"},
    {"agent": "PerplexityBot", "owner": "Perplexity", "role": "search", "label": "Perplexity search"},
    {"agent": "Perplexity-User", "owner": "Perplexity", "role": "agent", "label": "Perplexity browsing for a user"},
    {"agent": "Googlebot", "owner": "Google", "role": "search", "label": "Google Search + AI Overviews"},
    {"agent": "Google-Extended", "owner": "Google", "role": "training", "label": "Gemini training"},
    {"agent": "Bingbot", "owner": "Microsoft", "role": "search", "label": "Bing + Copilot"},
    {"agent": "Applebot-Extended", "owner": "Apple", "role": "training", "label": "Apple Intelligence training"},
]
AUTHORITY_HOSTS = ("who.int", "nih.gov", "ncbi.nlm.nih.gov", "pubmed", "icmr.gov.in", "nhs.uk", "cdc.gov",
                   "mohfw.gov.in", "asrm.org", "eshre.eu", "fogsi.org", "cochrane", "mayoclinic.org", "nice.org.uk")
CLINIC_TYPES = {"MedicalClinic", "MedicalOrganization", "Hospital", "LocalBusiness", "MedicalBusiness", "Physician"}
BOOKING_WORDS = re.compile(r"\b(book|appointment|consult(ation)?|schedule|enquir|inquir|call back|callback)\b", re.I)


class AuditError(ValueError):
    """The audit can't start (bad URL, blocked address, site unreachable). Shown to the user as is."""


# ---------------------------------------------------------------------------------------------------- safety

def _default_resolve(host: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, None)]


def check_public(url: str, resolve: Callable[[str], list[str]] = _default_resolve) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise AuditError("Enter a full website address starting with http:// or https://.")
    if parts.port not in (None, 80, 443):
        raise AuditError("Only standard web ports (80 and 443) can be audited.")
    try:
        ipaddress.ip_address(parts.hostname)
        addresses = [parts.hostname]  # a typed IP address is checked as is, never through DNS
    except ValueError:
        try:
            addresses = resolve(parts.hostname)
        except OSError as exc:
            raise AuditError(f"Can't find the website {parts.hostname}.") from exc
    if parts.hostname.lower() in ("localhost", "localhost.localdomain") or parts.hostname.lower().endswith(".localhost"):
        raise AuditError("That address points inside a private network and can't be audited.")
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise AuditError("That address points inside a private network and can't be audited.")


def normalise_site(raw: str) -> str:
    raw = raw.strip()
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    parts = urlsplit(raw)
    if not parts.hostname:
        raise AuditError("Enter a website address, e.g. https://www.example.com")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path or '/'}"


def _site_key(host: str) -> str:
    return host.lower().removeprefix("www.")


# ---------------------------------------------------------------------------------------------------- fetching

@dataclass
class Fetched:
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    text: str
    seconds: float
    redirects: int
    error: str | None = None


class Fetcher:
    def __init__(self, client: httpx.AsyncClient, resolve: Callable[[str], list[str]]) -> None:
        self.client, self.resolve = client, resolve
        self._checked: dict[str, str | None] = {}

    def _allowed(self, url: str) -> str | None:
        host = urlsplit(url).hostname or ""
        if host not in self._checked:
            try:
                check_public(url, self.resolve)
                self._checked[host] = None
            except AuditError as exc:
                self._checked[host] = str(exc)
        return self._checked[host]

    async def get(self, url: str) -> Fetched:
        start, current, hops = time.perf_counter(), url, 0
        while True:
            blocked = self._allowed(current)
            if blocked:
                return Fetched(url, current, 0, {}, "", 0.0, hops, blocked)
            try:
                async with self.client.stream("GET", current) as r:
                    if r.is_redirect and hops < MAX_REDIRECTS and r.headers.get("location"):
                        current, hops = urljoin(current, r.headers["location"]), hops + 1
                        continue
                    body = bytearray()
                    async for chunk in r.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BYTES:
                            break
                    text = bytes(body).decode(r.encoding or "utf-8", errors="replace")
                    return Fetched(url, current, r.status_code, {k.lower(): v for k, v in r.headers.items()},
                                   text, time.perf_counter() - start, hops)
            except httpx.HTTPError as exc:
                return Fetched(url, current, 0, {}, "", time.perf_counter() - start, hops, type(exc).__name__)


# ---------------------------------------------------------------------------------------------------- page parsing

def _jsonld_types(soup: BeautifulSoup) -> tuple[list[str], list[dict[str, Any]]]:
    types, items = [], []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                walk(x)
        elif isinstance(node, dict):
            t = node.get("@type")
            for name in (t if isinstance(t, list) else [t] if t else []):
                types.append(str(name))
            if t:
                items.append(node)
            for key in ("@graph", "mainEntity", "author", "reviewedBy", "publisher", "location", "department"):
                if key in node:
                    walk(node[key])

    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            walk(json.loads(tag.string or tag.get_text() or "null"))
        except (ValueError, TypeError):
            types.append("(invalid JSON-LD)")
    return types, items


_QUESTION_HEAD = re.compile(r"^(what|why|how|when|where|which|who|whom|whose|is|are|can|could|does|do|did|should|"
                            r"will|would|has|have|kya|kaise|kab|kyun|kitna|kitne)\b", re.I)


def _is_question_heading(text: str) -> bool:
    text = text.strip()
    return text.endswith("?") or bool(_QUESTION_HEAD.match(text))


def _answer_after(heading) -> int:
    """Words in the first paragraph (or list) right after a heading, before the next heading."""
    for node in heading.find_all_next(["h1", "h2", "h3", "h4", "p", "ul", "ol", "dd", "div"]):
        if node.name in ("h1", "h2", "h3", "h4"):
            return 0
        if node.name == "div" and (node.find(["p", "h2", "h3", "ul", "ol"]) or not node.get_text(strip=True)):
            continue  # a wrapper: its own children are checked next
        words = len(node.get_text(" ", strip=True).split())
        if words:
            return words
    return 0


def parse_page(f: Fetched, site_host: str) -> dict[str, Any]:
    soup = BeautifulSoup(f.text, "html.parser")
    for t in soup(["script", "style", "noscript", "template"]):
        if t.name != "script" or t.get("type") != "application/ld+json":
            t.extract()
    types, items = _jsonld_types(soup)
    text = " ".join(soup.get_text(" ").split())
    title = (soup.title.get_text(" ", strip=True) if soup.title else "")
    meta = {(m.get("name") or m.get("property") or "").lower(): (m.get("content") or "").strip()
            for m in soup.find_all("meta") if m.get("name") or m.get("property")}
    canonical = next((l.get("href") for l in soup.find_all("link") if "canonical" in (l.get("rel") or [])), None)
    links, internal, external = [], [], []
    for a in soup.find_all("a", href=True):
        href = urldefrag(urljoin(f.final_url, a["href"].strip()))[0]
        label = a.get_text(" ", strip=True)
        if href.startswith(("http://", "https://")):
            (internal if _site_key(urlsplit(href).hostname or "") == _site_key(site_host) else external).append(href)
            links.append((href, label))
        elif href.startswith("tel:"):
            links.append((href, label))
    images = soup.find_all("img")
    heading_tags = soup.find_all(["h2", "h3"])
    headings = [h.get_text(" ", strip=True) for h in heading_tags]
    q_tags = [h for h in heading_tags if _is_question_heading(h.get_text(" ", strip=True))]
    answer_words = [_answer_after(h) for h in q_tags]
    chrome = {id(n) for box in soup.find_all(["nav", "header", "footer"]) for n in box.find_all(["ol", "ul", "table"])}
    lists_tables = sum(1 for n in soup.find_all(["ol", "table"]) if id(n) not in chrome) + \
        sum(1 for n in soup.find_all("ul") if id(n) not in chrome and len(n.find_all("li", recursive=False)) >= 3
            and n.find_parent(["main", "article"]) is not None)
    https_page = f.final_url.startswith("https://")
    mixed = https_page and any((t.get("src") or t.get("href") or "").startswith("http://")
                               for t in soup.find_all(["img", "script", "iframe", "link"]) if t.name != "a")
    html = soup.find("html")
    return {
        "url": f.final_url, "status": f.status, "seconds": round(f.seconds, 2), "redirects": f.redirects,
        "content_type": f.headers.get("content-type", ""),
        "title": title, "description": meta.get("description", ""),
        "h1": [h.get_text(" ", strip=True) for h in soup.find_all("h1")],
        "canonical": urljoin(f.final_url, canonical) if canonical else None,
        "robots": (meta.get("robots", "") + " " + f.headers.get("x-robots-tag", "")).lower(),
        "lang": (html.get("lang") if html else None) or None,
        "viewport": "viewport" in meta,
        "og": bool(meta.get("og:title") and (meta.get("og:image") or meta.get("og:description"))),
        "og_image": meta.get("og:image"),
        "words": len(text.split()),
        "images": len(images), "images_no_alt": sum(1 for i in images if not (i.get("alt") or "").strip()),
        "internal_links": sorted(set(internal)), "external_links": sorted(set(external)),
        "tel_links": [h for h, _ in links if h.startswith("tel:")],
        "booking_links": [h for h, label in links if BOOKING_WORDS.search(label) or BOOKING_WORDS.search(h)],
        "forms": len(soup.find_all("form")),
        "schema_types": types, "schema_items": items,
        "question_headings": len(q_tags),
        "concise_answers": sum(1 for w in answer_words if 20 <= w <= 80),  # snippet / voice-answer length
        "lists_tables": lists_tables,
        "has_author": bool(re.search(r"\b(reviewed by|medically reviewed|written by|author)\b|\bDr\.\s", text, re.I))
        or any(t in ("Person", "Physician") for t in types),
        "has_dates": bool(meta.get("article:modified_time") or meta.get("article:published_time")
                          or any(("dateModified" in i or "datePublished" in i) for i in items)),
        "authority_links": [u for u in set(external) if any(h in u for h in AUTHORITY_HOSTS)],
        "mixed_content": mixed,
        "hreflang": any("alternate" in (l.get("rel") or []) and l.get("hreflang") for l in soup.find_all("link")),
    }


# ---------------------------------------------------------------------------------------------------- crawl

async def _sitemap_urls(fetcher: Fetcher, url: str, depth: int = 0) -> list[str]:
    f = await fetcher.get(url)
    if f.status != 200 or "<" not in f.text[:500]:
        return []
    locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", f.text)
    if "<sitemapindex" in f.text[:2000] and depth < 1:
        out: list[str] = []
        for child in locs[:5]:
            out.extend(await _sitemap_urls(fetcher, child, depth + 1))
        return out
    return locs


async def crawl(site: str, max_pages: int, client: httpx.AsyncClient,
                resolve: Callable[[str], list[str]]) -> dict[str, Any]:
    fetcher = Fetcher(client, resolve)
    home = await fetcher.get(site)
    if home.error or not home.status:
        raise AuditError(f"Couldn't open {site} ({home.error or 'no response'}).")
    if "zscaler" in home.text[:20000].lower():
        raise AuditError("Your company's network filter (Zscaler) blocked this website. Ask IT to allow it.")
    root = f"{urlsplit(home.final_url).scheme}://{urlsplit(home.final_url).netloc}"
    host = urlsplit(home.final_url).hostname or ""

    robots_f = await fetcher.get(root + "/robots.txt")
    robots_text = robots_f.text if robots_f.status == 200 and "<html" not in robots_f.text[:300].lower() else ""
    llms_f = await fetcher.get(root + "/llms.txt")
    llms_ok = llms_f.status == 200 and "<html" not in llms_f.text[:300].lower() and len(llms_f.text.strip()) > 20
    sitemap_refs = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots_text) or [root + "/sitemap.xml"]
    sitemap_urls: list[str] = []
    for ref in sitemap_refs[:3]:
        sitemap_urls.extend(await _sitemap_urls(fetcher, ref))

    pages: dict[str, dict[str, Any]] = {}
    queue = [home.final_url] + [u for u in sitemap_urls if _site_key(urlsplit(u).hostname or "") == _site_key(host)]
    seen = {urldefrag(u)[0].rstrip("/") for u in queue[:1]}
    first = parse_page(home, host) if "html" in home.headers.get("content-type", "html") else None
    if first:
        pages[home.final_url] = first
        queue.extend(first["internal_links"])
    queue = queue[1:]
    sem = asyncio.Semaphore(CONCURRENCY)

    async def visit(u: str) -> None:
        async with sem:
            f = await fetcher.get(u)
        if f.error and not f.status:
            pages[u] = {"url": u, "status": 0, "error": f.error}
            return
        if "html" not in f.headers.get("content-type", ""):
            return
        pages[f.final_url] = parse_page(f, host)

    while queue and len(pages) < max_pages:
        batch = []
        while queue and len(batch) < (max_pages - len(pages)):
            u = urldefrag(queue.pop(0))[0]
            key = u.rstrip("/")
            if key in seen or _site_key(urlsplit(u).hostname or "") != _site_key(host):
                continue
            if re.search(r"\.(pdf|jpe?g|png|gif|webp|svg|zip|mp4|mp3|docx?|xlsx?)(\?|$)", u, re.I):
                continue
            seen.add(key)
            batch.append(u)
        await asyncio.gather(*(visit(u) for u in batch))
        for p in list(pages.values()):
            for link in p.get("internal_links", []):
                if link.rstrip("/") not in seen:
                    queue.append(link)

    return {"root": root, "host": host, "https": home.final_url.startswith("https://"),
            "robots_txt": robots_text, "llms_txt": llms_ok, "sitemap_count": len(sitemap_urls),
            "sitemap_urls": set(u.rstrip("/") for u in sitemap_urls), "pages": list(pages.values())}


async def pagespeed(url: str, key: str | None, client: httpx.AsyncClient) -> dict[str, Any] | None:
    """Core Web Vitals (mobile) from PageSpeed Insights; None when it can't be checked."""
    if not key:
        return None
    try:
        r = await client.get(PSI_URL, params={"url": url, "strategy": "mobile", "category": "performance", "key": key},
                             timeout=90)
        data = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    if r.status_code != 200:
        return None
    lh = data.get("lighthouseResult", {})
    audits = lh.get("audits", {})
    field = data.get("loadingExperience", {}).get("metrics", {})
    return {
        "score": round((lh.get("categories", {}).get("performance", {}).get("score") or 0) * 100),
        "lcp": audits.get("largest-contentful-paint", {}).get("displayValue"),
        "cls": audits.get("cumulative-layout-shift", {}).get("displayValue"),
        "tbt": audits.get("total-blocking-time", {}).get("displayValue"),
        "field": {k: v.get("category") for k, v in field.items()
                  if k in ("LARGEST_CONTENTFUL_PAINT_MS", "INTERACTION_TO_NEXT_PAINT", "CUMULATIVE_LAYOUT_SHIFT_SCORE")},
    }


# ---------------------------------------------------------------------------------------------------- checks

@dataclass
class Check:
    id: str
    area: str            # seo | geo | aeo
    title: str
    weight: int
    score: float | None  # 0..1, None = not checked
    detail: str
    fix: str
    urls: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.score is None:
            return "na"
        return "pass" if self.score >= 0.95 else "warn" if self.score >= 0.6 else "fail"

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "area": self.area, "title": self.title, "weight": self.weight, "status": self.status,
                "score": None if self.score is None else round(self.score, 2), "detail": self.detail,
                "fix": self.fix, "urls": self.urls[:15], "affected": len(self.urls)}


def _ratio_check(cid, area, title, weight, pages, bad, ok_detail, bad_detail, fix) -> Check:
    flagged = [p["url"] for p in pages if bad(p)]
    score = 1 - len(flagged) / len(pages) if pages else None
    detail = ok_detail if not flagged else bad_detail.format(n=len(flagged), total=len(pages))
    return Check(cid, area, title, weight, score, detail, fix, flagged)


def robots_access(robots_txt: str, root: str) -> list[dict[str, Any]]:
    parser = RobotFileParser()
    parser.parse(robots_txt.splitlines())
    out = []
    for bot in AI_BOTS:
        named = re.search(rf"(?im)^\s*user-agent:\s*{re.escape(bot['agent'])}\s*$", robots_txt) is not None
        out.append({**bot, "allowed": parser.can_fetch(bot["agent"], root + "/"), "named": named})
    return out


def run_checks(site: dict[str, Any], speed: dict[str, Any] | None) -> tuple[list[Check], list[dict[str, Any]]]:
    pages_all = site["pages"]
    ok_pages = [p for p in pages_all if p.get("status") == 200]
    html = [p for p in ok_pages if "title" in p]
    content = [p for p in html if p["words"] >= 150]  # real content pages, not menus or thank-you pages
    bots = robots_access(site["robots_txt"], site["root"])
    types = Counter(t for p in html for t in p["schema_types"])
    items = [i for p in html for i in p["schema_items"]]
    clinic_items = [i for i in items if set([i.get("@type")] if isinstance(i.get("@type"), str) else i.get("@type") or []) & CLINIC_TYPES]
    c: list[Check] = []

    # ---- SEO (technical + on-page)
    c.append(Check("https", "seo", "Site uses HTTPS", 10, 1.0 if site["https"] else 0.0,
                   "Pages are served over HTTPS." if site["https"] else "The site opens over plain HTTP.",
                   "Serve every page over HTTPS and redirect http:// to https://."))
    broken = [p["url"] for p in pages_all if p.get("status", 0) >= 400 or p.get("status") == 0]
    c.append(Check("status", "seo", "Pages load without errors", 10,
                   1 - len(broken) / max(1, len(pages_all)), f"{len(broken)} of {len(pages_all)} pages returned an error."
                   if broken else "Every crawled page returned HTTP 200.", "Fix or redirect (301) pages that return 4xx/5xx, and update links pointing to them.", broken))
    c.append(Check("robots", "seo", "robots.txt present", 4, 1.0 if site["robots_txt"] else 0.0,
                   "robots.txt found." if site["robots_txt"] else "No robots.txt at the site root.",
                   "Add /robots.txt that allows crawling and points to the sitemap (Sitemap: https://…/sitemap.xml)."))
    c.append(Check("sitemap", "seo", "XML sitemap", 6, 1.0 if site["sitemap_count"] else 0.0,
                   f"Sitemap lists {site['sitemap_count']} URLs." if site["sitemap_count"] else "No XML sitemap found.",
                   "Publish /sitemap.xml with every indexable page and reference it in robots.txt."))
    if html:
        c.append(_ratio_check("title", "seo", "Page titles (30–60 characters)", 8, html,
                              lambda p: not 30 <= len(p["title"]) <= 60, "Every page has a well-sized title.",
                              "{n} of {total} pages have a missing, short or long title.",
                              "Write a unique 30–60 character title per page, main keyword first, brand last."))
        dup_titles = {t for t, n in Counter(p["title"] for p in html if p["title"]).items() if n > 1}
        c.append(_ratio_check("title_dup", "seo", "Unique titles", 5, html, lambda p: p["title"] in dup_titles,
                              "No duplicate titles.", "{n} pages share a title with another page.",
                              "Give each page its own title that says what is different about it."))
        c.append(_ratio_check("description", "seo", "Meta descriptions (70–160 characters)", 6, html,
                              lambda p: not 70 <= len(p["description"]) <= 160, "Every page has a good description.",
                              "{n} of {total} pages have a missing, short or long meta description.",
                              "Write a 70–160 character description per page that answers why to click."))
        c.append(_ratio_check("h1", "seo", "Exactly one H1 per page", 6, html, lambda p: len(p["h1"]) != 1,
                              "Every page has one H1.", "{n} of {total} pages have no H1 or more than one.",
                              "Use one H1 per page that matches the page's main topic."))
        c.append(_ratio_check("canonical", "seo", "Canonical URL", 5, html, lambda p: not p["canonical"],
                              "Every page declares a canonical URL.", "{n} of {total} pages have no canonical tag.",
                              'Add <link rel="canonical" href="…"> pointing to the preferred URL of each page.'))
        noindex = [p["url"] for p in html if "noindex" in p["robots"]]
        c.append(Check("noindex", "seo", "Pages open to indexing", 6, 1 - len(noindex) / len(html),
                       f"{len(noindex)} pages are marked noindex." if noindex else "No crawled page is blocked from Google.",
                       "Remove noindex from pages that should rank (keep it only on thank-you, search or admin pages).", noindex))
        c.append(_ratio_check("viewport", "seo", "Mobile viewport", 8, html, lambda p: not p["viewport"],
                              "Every page is set up for mobile.", "{n} of {total} pages lack a mobile viewport tag.",
                              '<meta name="viewport" content="width=device-width, initial-scale=1"> on every page.'))
        c.append(_ratio_check("alt", "seo", "Image alt text", 4, [p for p in html if p["images"]],
                              lambda p: p["images_no_alt"] > 0, "All images have alt text.",
                              "{n} of {total} pages have images without alt text.",
                              "Describe each meaningful image in its alt attribute (decorative images: alt=\"\")."))
        c.append(_ratio_check("thin", "seo", "Enough content (300+ words)", 5, html, lambda p: p["words"] < 300,
                              "Pages have substantial content.", "{n} of {total} pages have under 300 words.",
                              "Expand thin pages with useful detail, or merge them into stronger pages."))
        c.append(_ratio_check("lang", "seo", "Language declared", 2, html, lambda p: not p["lang"],
                              "Pages declare their language.", "{n} of {total} pages have no <html lang>.",
                              'Set <html lang="en-IN"> (or hi-IN on Hindi pages).'))
        c.append(_ratio_check("speed", "seo", "Server response under 1.5 s", 5, html, lambda p: p["seconds"] > 1.5,
                              "Pages respond quickly.", "{n} of {total} pages took over 1.5 s to respond.",
                              "Add caching/CDN and reduce server work on slow pages."))
        c.append(_ratio_check("redirects", "seo", "No redirect chains", 3, html, lambda p: p["redirects"] > 1,
                              "No page needs more than one redirect.", "{n} pages are reached through 2+ redirects.",
                              "Link straight to final URLs and collapse redirect chains into one 301."))
        c.append(_ratio_check("mixed", "seo", "No mixed content", 3, html, lambda p: p["mixed_content"],
                              "No insecure resources on HTTPS pages.", "{n} HTTPS pages load http:// resources.",
                              "Load every image, script and stylesheet over https://."))
        c.append(_ratio_check("og", "seo", "Social sharing tags (Open Graph)", 2, html, lambda p: not p["og"],
                              "Pages have Open Graph tags.", "{n} of {total} pages lack og:title/og:image.",
                              "Add og:title, og:description and og:image so shared links show a preview."))
        known = {p["url"].rstrip("/") for p in ok_pages}
        missing = [p["url"] for p in html if site["sitemap_count"] and p["url"].rstrip("/") not in site["sitemap_urls"]]
        if site["sitemap_count"]:
            c.append(Check("sitemap_cover", "seo", "Crawled pages are in the sitemap", 3, 1 - len(missing) / len(html),
                           f"{len(missing)} crawled pages are missing from the sitemap." if missing
                           else "The sitemap covers the crawled pages.", "Add every indexable page to the sitemap.", missing))
        dead = sorted({l for p in html for l in p["internal_links"] if l.rstrip("/") in
                       {q["url"].rstrip("/") for q in pages_all if q.get("status", 200) >= 400}})
        c.append(Check("broken_links", "seo", "No links to broken pages", 6, 0.0 if dead else 1.0,
                       f"{len(dead)} internal links point to broken pages." if dead else "No internal links to broken pages.",
                       "Update or remove links to pages that return errors.", dead))
        del known
    c.append(Check("cwv", "seo", "Core Web Vitals (mobile)", 8,
                   None if speed is None else min(1.0, speed["score"] / 90),
                   "Not checked: add a free PAGESPEED_API_KEY to .env." if speed is None else
                   f"Performance {speed['score']}/100 · LCP {speed['lcp']} · CLS {speed['cls']} · TBT {speed['tbt']}",
                   "Compress images, defer non-critical scripts, and reserve space for images/ads to cut LCP and CLS."))

    # ---- GEO (being found and cited by AI answer engines)
    search_bots = [b for b in bots if b["role"] == "search"]
    blocked_search = [f"{b['agent']} ({b['label']})" for b in search_bots if not b["allowed"]]
    c.append(Check("ai_search_access", "geo", "AI search crawlers allowed", 14, 1 - len(blocked_search) / len(search_bots),
                   "ChatGPT, Claude, Perplexity, Google and Bing search crawlers can read the site." if not blocked_search
                   else "Blocked in robots.txt: " + ", ".join(blocked_search),
                   "Allow OAI-SearchBot, Claude-SearchBot, PerplexityBot, Googlebot and Bingbot in robots.txt "
                   "(blocking them keeps the site out of AI answers).", blocked_search))
    c.append(Check("llms_txt", "geo", "llms.txt", 6, 1.0 if site["llms_txt"] else 0.0,
                   "llms.txt found." if site["llms_txt"] else "No /llms.txt guide for AI systems.",
                   "Publish /llms.txt (a draft is generated below) listing your key pages with one-line summaries."))
    org = any(t in types for t in ("Organization", "MedicalOrganization", "MedicalClinic", "Hospital"))
    c.append(Check("org_schema", "geo", "Organisation identity (schema)", 10, 1.0 if org else 0.0,
                   "Organisation schema found." if org else "No Organization/MedicalOrganization structured data.",
                   "Add MedicalOrganization JSON-LD on the home page with name, logo, url and sameAs links "
                   "(use the Schema & llms.txt page)."))
    same_as = any(i.get("sameAs") for i in items)
    c.append(Check("same_as", "geo", "Entity links (sameAs)", 5, 1.0 if same_as else 0.0,
                   "sameAs links tie the brand to its profiles." if same_as else "No sameAs links in structured data.",
                   "List official profiles (Wikipedia, LinkedIn, YouTube, Instagram, Google Business) in sameAs."))
    if content:
        c.append(_ratio_check("eeat_author", "geo", "Medical author / reviewer shown", 12, content,
                              lambda p: not p["has_author"], "Content shows who wrote or reviewed it.",
                              "{n} of {total} content pages don't say which doctor wrote or reviewed them.",
                              "Show 'Medically reviewed by Dr. … (qualification)' with a link to the doctor's profile, "
                              "and Physician/Person schema."))
        c.append(_ratio_check("eeat_dates", "geo", "Published / updated dates", 6, content,
                              lambda p: not p["has_dates"], "Pages show when they were updated.",
                              "{n} of {total} content pages have no machine-readable date.",
                              "Add datePublished/dateModified (Article schema or article:modified_time)."))
        c.append(_ratio_check("citations", "geo", "Cites authoritative sources", 8, content,
                              lambda p: not p["authority_links"], "Content links to authoritative sources.",
                              "{n} of {total} content pages cite no medical authority (WHO, ICMR, NIH, NHS…).",
                              "Back key medical claims with links to WHO, ICMR, NIH/PubMed, ESHRE or FOGSI."))
        c.append(_ratio_check("depth", "geo", "In-depth answers (600+ words)", 6, content, lambda p: p["words"] < 600,
                              "Content pages go into depth.", "{n} of {total} content pages are under 600 words.",
                              "Cover each topic fully: what it is, who it's for, steps, risks, costs, success factors."))
    else:
        for cid, title, w in (("eeat_author", "Medical author / reviewer shown", 12),
                              ("eeat_dates", "Published / updated dates", 6), ("citations", "Cites authoritative sources", 8),
                              ("depth", "In-depth answers (600+ words)", 6)):
            c.append(Check(cid, "geo", title, w, None, "No content pages found to check.", ""))

    # GEO: AI assistants that open a page for a user while answering (ChatGPT-User, Claude-User, Perplexity-User)
    agent_bots = [b for b in bots if b["role"] == "agent"]
    blocked_agents = [f"{b['agent']} ({b['label']})" for b in agent_bots if not b["allowed"]]
    c.append(Check("agent_access", "geo", "AI assistants can open pages for users", 6, 1 - len(blocked_agents) / len(agent_bots),
                   "ChatGPT, Claude and Perplexity can open pages while answering a user." if not blocked_agents
                   else "Blocked in robots.txt: " + ", ".join(blocked_agents),
                   "Allow ChatGPT-User, Claude-User and Perplexity-User in robots.txt.", blocked_agents))

    # ---- AEO (chosen as THE answer: featured snippets, People Also Ask, AI Overviews, voice assistants)
    if content:
        c.append(_ratio_check("aeo_questions", "aeo", "Questions as headings", 14, content,
                              lambda p: not p["question_headings"], "Content pages use real questions as headings.",
                              "{n} of {total} content pages have no question headings (H2/H3).",
                              "Turn sections into the questions patients search, e.g. \u201cWhat is the cost of IVF?\u201d, as H2/H3."))
        asked = [p for p in content if p["question_headings"]]
        if asked:
            c.append(_ratio_check("aeo_answer_first", "aeo", "Short direct answer under each question", 16, asked,
                                  lambda p: p["concise_answers"] * 2 < p["question_headings"],
                                  "Questions are answered in 20\u201380 words straight away.",
                                  "{n} of {total} pages with questions don't answer most of them in 20\u201380 words right below the heading.",
                                  "Start each answer with one 40\u201360-word paragraph that fully answers the question, then add detail. "
                                  "This is the text featured snippets and voice assistants read out."))
            c.append(_ratio_check("aeo_faq_schema", "aeo", "FAQ schema on question pages", 10, asked,
                                  lambda p: "FAQPage" not in p["schema_types"] and "QAPage" not in p["schema_types"],
                                  "Pages with questions carry FAQPage schema.",
                                  "{n} of {total} pages with questions have no FAQPage schema.",
                                  "Add FAQPage JSON-LD with the same questions and answers shown on the page (Schema & llms.txt page)."))
        else:
            for cid, title, w in (("aeo_answer_first", "Short direct answer under each question", 16),
                                  ("aeo_faq_schema", "FAQ schema on question pages", 10)):
                c.append(Check(cid, "aeo", title, w, None, "No pages with question headings to check yet.", ""))
        c.append(_ratio_check("aeo_lists", "aeo", "Steps and comparisons as lists or tables", 8, content,
                              lambda p: not p["lists_tables"], "Content uses numbered steps, lists or tables.",
                              "{n} of {total} content pages have no numbered list, list or table in the main content.",
                              "Show processes as numbered steps and comparisons (costs, options) as tables: the formats snippets lift."))
    else:
        for cid, title, w in (("aeo_questions", "Questions as headings", 14), ("aeo_answer_first", "Short direct answer under each question", 16),
                              ("aeo_faq_schema", "FAQ schema on question pages", 10), ("aeo_lists", "Steps and comparisons as lists or tables", 8)):
            c.append(Check(cid, "aeo", title, w, None, "No content pages found to check.", ""))
    fields = {"address": "address", "telephone": "telephone", "openingHours": "opening hours", "geo": "map coordinates"}
    present = {k for i in clinic_items for k in fields if i.get(k) or (k == "openingHours" and i.get("openingHoursSpecification"))}
    missing_fields = [label for k, label in fields.items() if k not in present]
    c.append(Check("clinic_schema", "aeo", "Clinic answers: address, phone, hours", 12,
                   0.0 if not clinic_items else len(present) / len(fields),
                   "No MedicalClinic or LocalBusiness schema, so \u201cnear me\u201d answers can't use your details." if not clinic_items else
                   ("Clinic schema with address, phone, hours and location." if not missing_fields else "Clinic schema is missing: " + ", ".join(missing_fields)),
                   "Add MedicalClinic JSON-LD per centre with address, telephone, openingHoursSpecification and geo "
                   "(Schema & llms.txt page)."))
    c.append(Check("physician_schema", "aeo", "Doctors as structured data", 6, 1.0 if "Physician" in types else 0.0,
                   "Physician schema found." if "Physician" in types else "No Physician schema for your doctors.",
                   "Add Physician JSON-LD on each doctor page (name, specialty, qualifications, clinic)."))
    if html:
        c.append(_ratio_check("rendered", "aeo", "Answers readable without JavaScript", 10, html, lambda p: p["words"] < 80,
                              "Pages show their content in the HTML.",
                              "{n} of {total} pages show almost no text without JavaScript.",
                              "Render the main content on the server: many answer engines don't run JavaScript."))
    return c, bots


def area_scores(checks: list[Check]) -> dict[str, dict[str, Any]]:
    out = {}
    for area in ("seo", "geo", "aeo"):
        mine = [c for c in checks if c.area == area and c.score is not None]
        total = sum(c.weight for c in mine)
        out[area] = {"score": round(100 * sum(c.weight * c.score for c in mine) / total) if total else None,
                     "passed": sum(1 for c in mine if c.status == "pass"),
                     "warnings": sum(1 for c in mine if c.status == "warn"),
                     "failed": sum(1 for c in mine if c.status == "fail"),
                     "skipped": sum(1 for c in checks if c.area == area and c.score is None)}
    return out


# ---------------------------------------------------------------------------------------------------- generators

def llms_txt(name: str, summary: str, pages: list[dict[str, Any]]) -> str:
    good = [p for p in pages if p.get("status") == 200 and p.get("title") and "noindex" not in p.get("robots", "")]
    good.sort(key=lambda p: (urlsplit(p["url"]).path.count("/"), -p.get("words", 0)))
    lines = [f"# {name}", "", f"> {summary}".rstrip(), "", "## Key pages", ""]
    for p in good[:40]:
        desc = p.get("description") or ""
        lines.append(f"- [{p['title']}]({p['url']})" + (f": {desc}" if desc else ""))
    return "\n".join(lines).strip() + "\n"


def robots_snippet() -> str:
    allow = [b["agent"] for b in AI_BOTS if b["role"] in ("search", "agent")]
    return "\n".join(f"User-agent: {a}\nAllow: /\n" for a in allow) + "\n# Training crawlers are a separate choice: GPTBot, ClaudeBot, Google-Extended, Applebot-Extended\n"


_PROFILE_HOSTS = ("facebook.com", "instagram.com", "youtube.com", "linkedin.com", "twitter.com", "x.com",
                  "wikipedia.org", "pinterest.com", "threads.net")
_NOT_PROFILE = re.compile(r"/(share|sharer|intent|dialog|plugins|embed|watch|shorts|p|reel|status|hashtag|search)\b"
                          r"|[?&](url|u|text)=", re.I)


def _profiles(urls) -> list[str]:
    """Official social profiles only: one per platform, never share buttons, posts or videos."""
    best: dict[str, str] = {}
    for u in urls:
        parts = urlsplit(u)
        host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
        platform = next((h for h in _PROFILE_HOSTS if host == h or host.endswith("." + h)), None)
        segments = [s for s in parts.path.split("/") if s]
        if not platform or _NOT_PROFILE.search(u) or not segments or len(segments) > (3 if platform == "linkedin.com" else 2):
            continue
        clean = f"https://{'www.' if platform != 'wikipedia.org' else ''}{host}/{'/'.join(segments)}"
        if platform not in best or len(clean) < len(best[platform]):
            best[platform] = clean
    return sorted(best.values())


def prefill(site: dict[str, Any]) -> dict[str, Any]:
    """What the schema generator can start from: brand name, logo, phone and social profiles found on the site."""
    home = next((p for p in site["pages"] if p.get("status") == 200 and p.get("title")), {})
    name = re.split(r"\s+[|\-–:]\s+", home.get("title", ""))[-1].strip() if home.get("title") else ""
    social = _profiles(u for p in site["pages"] for u in p.get("external_links", []))
    tel = next((t for p in site["pages"] for t in p.get("tel_links", [])), "")
    return {"name": name, "url": site["root"] + "/", "logo": home.get("og_image") or "", "telephone": tel.removeprefix("tel:"),
            "sameAs": social, "description": home.get("description", "")}


# ---------------------------------------------------------------------------------------------------- entry point

async def audit_site(raw_url: str, max_pages: int = 25, *, transport: httpx.AsyncBaseTransport | None = None,
                     resolve: Callable[[str], list[str]] = _default_resolve,
                     pagespeed_key: str | None = None) -> dict[str, Any]:
    site_url = normalise_site(raw_url)
    check_public(site_url, resolve)
    max_pages = max(1, min(int(max_pages), 100))
    started = time.time()
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.8"},
                                 timeout=PAGE_TIMEOUT, follow_redirects=False, transport=transport) as client:
        site = await crawl(site_url, max_pages, client, resolve)
        speed = await pagespeed(site["root"] + "/", pagespeed_key, client)
    checks, bots = run_checks(site, speed)
    scores = area_scores(checks)
    pf = prefill(site)
    summary_pages = [{"url": p["url"], "status": p.get("status"), "title": p.get("title", ""),
                      "words": p.get("words", 0), "schema": sorted(set(p.get("schema_types", []))),
                      "seconds": p.get("seconds"), "error": p.get("error")} for p in site["pages"]]
    return {
        "site": site["root"], "host": site["host"], "audited_at": int(started), "seconds": round(time.time() - started, 1),
        "pages_crawled": len(site["pages"]), "max_pages": max_pages, "scores": scores,
        "checks": sorted((c.as_dict() for c in checks), key=lambda c: ({"fail": 0, "warn": 1, "pass": 3, "na": 4}[c["status"]], -c["weight"])),
        "bots": bots, "pages": summary_pages, "speed": speed,
        "llms_txt": llms_txt(pf["name"] or site["host"], pf["description"] or f"Official website of {pf['name'] or site['host']}.", site["pages"]),
        "robots_snippet": robots_snippet(), "prefill": pf,
    }
