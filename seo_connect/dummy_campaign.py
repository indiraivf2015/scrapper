"""Offline DUMMY-DATA mode for the regional campaign modules (no network, no API keys).

install() replaces regional_brief, build_campaign, campaign_trends and generate_content with deterministic
look-alikes that return the same shapes as the live versions (and run the real NMC checks on the made-up
copy), wherever those names were imported (server.py does `from ... import build_campaign`, etc.).
Everything is made up; Udaipur / Rajasthan gets local detail, other territories a generic fallback.
"""

from __future__ import annotations

import calendar as cal
import hashlib
import re
import sys
from typing import Any

from . import campaign, regional_research, scriptgen
from .campaign import (CAMPAIGN_CHANNELS, TRENDS_TIMEFRAME, _compact_keywords, _is_local, check_ads,
                       apply_funnels, check_sources, compact_social, compact_trends, month_dates, pick_trend_keywords)
from .blogplans import DEFAULT_MIX, FUNNELS, interleave, quotas
from .config import Settings
from .geo import Territory
from .regional import events_for, languages_for, nmc_flags, safe_angle
from .scriptgen import post_check
from .trends import TrendsError, dummy_trends

MODEL = "dummy-data"
_USAGE = {"input_tokens": 0, "output_tokens": 0}
_WHO, _MOHFW, _ICMR = "https://www.who.int/campaigns", "https://mohfw.gov.in/", "https://www.icmr.gov.in/"
_TOURISM, _RAJ, _PANCHANG = "https://tourism.rajasthan.gov.in/", "https://rajasthan.gov.in/", "https://www.drikpanchang.com/"


def _n(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def _cyc(seq: list, i: int, *seed: Any):
    return seq[(i + _n(*seed)) % len(seq)] if seq else None


def _title(text: str) -> str:
    small = {"in", "of", "for", "to", "and", "or", "vs", "with", "a", "an", "the", "at", "on", "near", "me"}
    words = [w if (i and w in small) else w.capitalize() for i, w in enumerate(text.split())]
    return re.sub(r"\bIvf\b", "IVF", " ".join(words))


def _term(topic: str) -> str:
    return "IVF" if "ivf" in topic.lower() else topic.strip() or "healthcare"


# ---------------------------------------------------------------- territory context

def _ctx(t: Territory) -> dict[str, Any]:
    state = t.state or (t.states[0] if len(t.states) == 1 else None)
    udaipur = "udaipur" in t.label.lower()
    raj = udaipur or state == "Rajasthan"
    place = t.short_name
    if udaipur:
        langs = {"primary": "Hindi (Devanagari)", "others": ["Mewari (mostly spoken)", "Rajasthani / Marwari", "Hinglish", "English"],
                 "script": "Devanagari for Hindi and festival greetings; Roman script for Hinglish captions",
                 "tone_notes": "Warm, respectful and plain. Use the formal 'aap'. A Mewari touch such as 'Khamma Ghani' suits "
                               "greetings. Fertility is a private subject, so avoid blame and keep the tone family-inclusive."}
        hooks = ["Evenings by Lake Pichola and Fateh Sagar", "Mewar's festival calendar", "Families travelling in from Rajsamand, Chittorgarh and Dungarpur",
                 "Udaipur's wedding and tourist season", "Hindi-Mewari conversations at home"]
    else:
        ls = list(dict.fromkeys(l for s in (t.states or ((state,) if state else ())) for l in languages_for(s)))[:4] or ["Hindi"]
        langs = {"primary": ls[0], "others": ls[1:] + ["English"], "script": f"Native script for {ls[0]}; Roman script for English captions",
                 "tone_notes": "Warm, respectful and plain language; avoid jargon and blame. Fertility is a private subject, "
                               "so keep the tone family-inclusive."}
        hooks = [f"Everyday life in {place}", f"Local festivals and seasons in {place}", f"Families across {state or 'the region'}"]
    return {"state": state, "udaipur": udaipur, "raj": raj, "place": place, "langs": langs, "hooks": hooks,
            "nearby": ["Rajsamand", "Chittorgarh", "Bhilwara", "Dungarpur", "Banswara", "Pratapgarh"] if udaipur else [state or "India"]}


# month -> (day or "d1/d2", name, type, impact, where, why, angle, verify, source)
_UDAIPUR = {
    "01": [("14", "Makar Sankranti kite festival", "festival", "medium", "Udaipur rooftops and city lakes", "Family rooftop gatherings; a high-reach greeting moment.", "Wishes-only greeting with kite and sesame motifs.", False, _RAJ)],
    "02": [("13/15", "Udaipur World Music Festival", "local_event", "medium", "Udaipur old city", "Draws visitors and younger audiences to the lakeside venues.", "Culture-led awareness reel; no promotion at the venue.", True, _TOURISM)],
    "03": [("21", "Gangaur and Mewar Festival", "festival", "high", "Gangaur Ghat, Lake Pichola, Udaipur", "Women-centred festival with a boat procession; very high local engagement.", "Wishes-only greeting in Hindi with a Mewari line; Rajasthani folk motifs, no medical imagery.", True, _TOURISM)],
    "04": [("21", "Gangaur and Mewar Festival", "festival", "high", "Gangaur Ghat, Lake Pichola, Udaipur", "Women-centred festival with a boat procession; very high local engagement.", "Wishes-only greeting in Hindi with a Mewari line; Rajasthani folk motifs, no medical imagery.", True, _TOURISM)],
    "08": [("14", "Hariyali Amavasya and Teej fairs", "fair", "medium", "Fateh Sagar and Sahelion ki Bari, Udaipur", "Monsoon fairs where families and women gather by the lakes.", "Wishes-only monsoon greeting with green and lake motifs.", True, _TOURISM)],
    "12": [("21/30", "Shilpgram Utsav", "fair", "medium", "Shilpgram, Udaipur", "A craft and folk-arts fair that brings regional and tourist footfall.", "Craft-themed awareness post; wishes only if a greeting is used.", True, _TOURISM)],
}
_HEALTH_DAYS = {"03": (8, "International Women's Day"), "05": (28, "Menstrual Hygiene Day"), "07": (25, "World Embryologist Day"),
                "11": (14, "World Diabetes Day"), "04": (7, "World Health Day")}
_SEASON = {1: "Cold, dry winter mornings in Rajasthan; peak tourist and wedding season.", 2: "Mild late winter; wedding season winds down.",
           3: "Warming up; harvest and Holi-period gatherings.", 4: "Hot and dry; clinic visits shift to mornings.",
           5: "Peak summer heat; school holidays and travel.", 6: "Pre-monsoon heat; farm families busy with sowing.",
           7: "Monsoon begins; the lakes fill and travel from villages gets harder.", 8: "Monsoon at its height; festival season begins.",
           9: "Late monsoon; Navratri preparations begin.", 10: "Pleasant weather; Navratri, Dussehra and the start of the tourist season.",
           11: "Diwali shopping; winter wedding season begins.", 12: "Cool and dry; peak wedding and tourist season."}


def _channel_notes(channels: tuple[str, ...], ctx: dict) -> list[str]:
    notes = {"instagram": "Reels and carousels in Hinglish reach the 18-35 audience; keep overlays short, Hindi in Devanagari.",
             "youtube": "Hindi explainers of 6-10 minutes plus Shorts; add Hindi titles and captions.",
             "facebook": "Family and older audiences read longer Hindi posts and Q&A posts; evenings work best.",
             "blog": "People search in Hindi and English; publish bilingual FAQ-style pages with local place names.",
             "gbp": "Keep Business Profile updates factual: address, services, timings; answer questions politely.",
             "google_ads": "Search in Hindi and English; geo-target the city and nearby districts and add negative keywords."}
    return [notes[c] for c in channels if c in notes]


def _events(territory: Territory, month: str, ctx: dict) -> list[dict[str, Any]]:
    year, mon = month.split("-")
    last = cal.monthrange(int(year), int(mon))[1]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(date, name, typ, impact, where, why, angle, verify, source):
        key = re.sub(r"[^a-z]", "", name.lower())
        if key in seen or any(key in s or s in key for s in seen):
            return
        seen.add(key)
        out.append({"date": date, "name": name, "type": typ, "impact": impact, "where": where, "why_it_matters": why,
                    "content_angle": angle, "verify": verify, "source": source})

    if ctx["udaipur"]:
        for d, *rest in _UDAIPUR.get(mon, []):
            date = "/".join(f"{year}-{mon}-{x}" for x in d.split("/"))
            add(date, *rest)
    for state in (territory.states or ((ctx["state"],) if ctx["state"] else ()))[:10]:
        for e in events_for(month, state):
            regional = e["regional"] and (not ctx["state"] or state == ctx["state"] or len(territory.states) < 5)
            greet = e["kind"] in ("festival", "national")
            add(e["date"], e["name"], "festival" if e["kind"] == "festival" else "national_day" if e["kind"] == "national" else "health_day",
                "high" if regional and e["kind"] == "festival" else "medium",
                f"{ctx['place']}" if regional else "Pan-India",
                "Widely observed; a good moment for a warm, wishes-only post." if greet else "Public-health observance that suits plain-language awareness content.",
                "Wishes-only greeting (Class C): festive motifs, no offer, CTA or service mention." if greet
                else "Awareness post (Class A) citing public sources; no promotion of the practice.",
                bool(e["verify"]), _PANCHANG if e["kind"] == "festival" else _MOHFW)
    if mon in _HEALTH_DAYS:
        d, name = _HEALTH_DAYS[mon]
        add(f"{year}-{mon}-{d:02d}", name, "health_day", "medium", "Pan-India", "Observance linked to women's and reproductive health conversations.",
            "Awareness post (Class A) with general facts from WHO / MoHFW; no promotion.", False, _WHO)
    if ctx["raj"] and mon in ("11", "12", "01", "02"):
        add(f"{year}-{mon}-01/{year}-{mon}-{last:02d}", "Wedding season", "wedding_season", "medium", ctx["place"],
            "Families are together and travelling; planning-for-the-future conversations are common.",
            "Family-inclusive awareness content; avoid pressure on newly married couples.", False, _RAJ)
    return out[:12]


async def regional_brief(settings: Settings, territory: Territory, month: str, channels: tuple[str, ...],
                         topic: str | None = None, *, refresh: bool = False, client: Any = None) -> dict[str, Any]:
    topic = topic or getattr(settings, "specialty", None) or "healthcare"
    ctx, term = _ctx(territory), _term(topic)
    place, mon = ctx["place"], int(month[5:])
    if ctx["udaipur"]:
        summary = ("Udaipur, the 'City of Lakes' in the Mewar region of southern Rajasthan, is a tourism hub and a referral centre for "
                   "specialist care across Mewar and nearby tribal districts. Households range from urban nuclear families to joint "
                   "families and migrant workers; many patients travel in from smaller towns and villages.")
    elif ctx["raj"]:
        summary = "Rajasthan combines large urban centres with dispersed rural districts; joint-family decision making and travel distance shape care-seeking."
    else:
        summary = f"{territory.label} is the focus area for this dummy brief. Care-seeking is shaped by family decision making, travel distance and local language."
    brief = {
        "territory_summary": summary, "languages": ctx["langs"], "events": _events(territory, month, ctx),
        "seasonal_context": [_SEASON[mon]] + (["Lake views and festivals bring visitors; clinics see fewer local appointments during peak tourist weeks."] if ctx["udaipur"] and mon in (10, 11, 12, 1, 2) else []),
        "cultural_nuances": ["Elders and in-laws often take part in family health decisions; address the whole family, not only one partner.",
                             "Fertility conversations are private; avoid blame and keep wording gentle.",
                             "Festival greetings should use the correct local name and spelling."]
                            + (["Mewar's royal heritage and lake imagery are a source of local pride; use them respectfully."] if ctx["udaipur"] else []),
        "health_context": [{"point": f"Awareness of {term} is growing, but myths and hesitation to seek an early consultation remain common (qualitative; no figure cited).", "source": _ICMR},
                           {"point": "Fertility advice depends on the individual; a qualified specialist should assess both partners.", "source": _MOHFW},
                           {"point": "NMC rules limit healthcare advertising to awareness, factual information and greetings.", "source": "https://www.nmc.org.in/"}],
        "audience_insights": [f"People search '{term.lower()} in {place}' in both Hindi and English.",
                              "Questions focus on process, cost clarity, travel and who should attend appointments.",
                              "Many couples first discuss options with family, then search online late in the evening."],
        "channel_notes": _channel_notes(channels, ctx),
        "local_search_terms": [f"{term.lower()} in {place.lower()}", f"{term.lower()} centre {place.lower()}", f"{term.lower()} cost {place.lower()}",
                               f"fertility specialist {place.lower()}", f"{term.lower()} near me"]
                              + (["\u0906\u0908\u0935\u0940\u090f\u092b \u0909\u0926\u092f\u092a\u0941\u0930", "\u092c\u093e\u0902\u091d\u092a\u0928 \u0909\u092a\u091a\u093e\u0930 \u0909\u0926\u092f\u092a\u0941\u0930", "test tube baby udaipur"] if ctx["udaipur"] else []),
        "sensitivities": ["No religious, caste or gender stereotyping.", "Do not combine deity imagery with medical or pregnancy visuals.",
                          "No sex-selection cues (PC-PNDT Act) and no solicitation of donors or surrogates.",
                          "No patient stories, faces or reports."],
    }
    sources = [{"url": u, "title": t} for u, t in [(_TOURISM, "Rajasthan Tourism"), (_RAJ, "Government of Rajasthan"), (_PANCHANG, "Drik Panchang festival calendar"),
                                                   (_MOHFW, "Ministry of Health and Family Welfare"), (_ICMR, "Indian Council of Medical Research"),
                                                   (_WHO, "WHO health campaigns"), ("https://www.nmc.org.in/", "National Medical Commission")]]
    return {"territory": territory.to_dict(), "month": month, "channels": list(channels), "brief": brief, "sources": sources,
            "model": MODEL, "usage": {**_USAGE, "web_searches": 0}, "generated_at": 1_790_000_000 + _n(territory.label, month) % 1000, "cached": False}


# ---------------------------------------------------------------- trends

async def campaign_trends(keywords: list[dict[str, Any]], state: str | None, seed: str = "", *, transport: Any = None,
                          serpapi_key: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    terms = pick_trend_keywords(keywords, seed)
    if not terms:
        return None, "no short keywords to look up"
    try:
        result = dummy_trends(terms, state, TRENDS_TIMEFRAME)
    except TrendsError as exc:
        return None, str(exc)
    if not compact_trends(result):
        return None, f"no Google Trends data for these keywords in {state or 'India'}"
    return result, None


# ---------------------------------------------------------------- campaign

_THEMES = [("Consultation basics", "{kw}: what to know before a first consultation"), ("Myths and facts", "Myths and facts about {kw}"),
           ("Questions for the specialist", "Questions to ask a specialist about {kw}"), ("Process explained", "{kw} in {place}: the process, step by step"),
           ("Emotional readiness", "Preparing emotionally and practically for {kw}"), ("Family conversations", "Family conversations about {kw}: a gentle guide"),
           ("Understanding reports", "Reading your reports: a plain-language guide to {kw}"), ("Health factors", "Everyday health factors people ask about in {kw}")]
_OUTLINES = {
    "Reel": ["0-2s hook line on screen", "2-10s the common question, in plain words", "10-25s three simple facts, one per beat",
             "25-35s local touch ({place})", "35-42s consult a qualified specialist for personal advice", "42-45s closing card with AI mark"],
    "Short": ["0-2s hook line", "2-15s the question and a plain answer", "15-40s two or three facts", "40-55s consult a specialist; AI mark"],
    "Long video": ["0:00 intro and why this matters", "1:00 the basics in plain language", "3:00 the process step by step", "6:00 questions families ask",
                   "8:00 when to consult a specialist and wrap-up"],
    "Carousel": ["Slide 1 hook", "Slide 2 the question", "Slides 3-5 plain facts", "Slide 6 a local touch", "Slide 7 consult a specialist", "Slide 8 AI mark and source"],
    "Static post": ["Headline", "One supporting line", "Caption with a consult-a-specialist line"],
    "Blog post": ["Intro (120 words)", "H2 basics (300 words)", "H2 the process (350 words)", "H2 in {place} (250 words)", "FAQ section (300 words)", "When to consult a specialist (150 words)"],
    "FAQ page": ["Short intro", "8 questions with plain answers", "When to consult a specialist"],
    "Guide": ["Overview", "Step-by-step sections", "Checklist for the first visit", "FAQ"],
}


def _outline(fmt: str, place: str) -> list[str]:
    base = _OUTLINES.get(fmt) or ["Opening (1-2 lines)", "Two or three plain points", "Consult-a-specialist close"]
    return [x.format(place=place) for x in base]


def _text(x: Any) -> str:
    return str(x.get("text") or x.get("query") or x.get("question") or "") if isinstance(x, dict) else str(x)


def _ads(ctx: dict, brand: str, term: str, topic: str, pool: list[str], weeks: int, start: str, rows: list[dict], insights: list[str],
         specialist: str) -> list[dict[str, Any]]:
    place = ctx["place"]
    heads = [f"{term} Care in {place}", f"{term} Consultation {place}", "Understand Your Options", f"Meet a {specialist.title()}"[:30], "Ask Questions First",
             f"{term} Process Explained", "Plan Your First Visit", f"Fertility Care Near {place}", "Counselling and Support", "Care Guided by Your Doctor",
             f"{term} Information Hub", "Clear, Factual Guidance", f"Learn About {term}", f"{brand} {place}", "Evidence-Based Information"]
    heads = [h for h in dict.fromkeys(heads) if len(h) <= 30]
    descs = [f"Learn how {term} works and what to ask. Consult a qualified {specialist} for advice.",
             f"Factual information on {term} services, facilities and timings at {brand}.",
             "Understand each step of the process before you decide. Outcomes vary by individual.",
             f"Find our {place} centre address, services and consultation timings. Call to enquire."]
    descs = [d if len(d) <= 90 else d[:87].rsplit(" ", 1)[0] + "..." for d in descs]
    themes = ["Process and first consultation", "Costs and what charges include", "Local centre and facilities", "Questions before you start", "Family and emotional support"]
    negatives = ["jobs", "vacancy", "salary", "careers", "course", "training", "free treatment", "egg donor", "sperm donor", "surrogate wanted", "competitor", "diy"]
    out = []
    for w in range(weeks):
        kws = [pool[(w * 3 + j) % len(pool)] for j in range(min(5, max(3, len(pool))))]
        kws = list(dict.fromkeys(kws))
        marked = [f"[{k}]" if j == 0 else f'"{k}"' if j == 1 else k for j, k in enumerate(kws)]
        row = rows[w % len(rows)] if rows else None
        out.append({"week": w + 1, "name": f"{term} - {themes[w % len(themes)]}", "theme": themes[w % len(themes)], "keywords": marked,
                    "negative_keywords": negatives, "geo_targets": [place, ctx["state"] or "India"] + ctx["nearby"][:4],
                    "schedule": "Daily 7:00-22:00; raise bids slightly 19:00-22:00 when families search together",
                    "headlines": heads[:15], "descriptions": descs,
                    "landing_page_brief": f"Page on {term} at {brand}, {place}: plain-language process, facilities, address and timings, FAQ, and a 'consult a qualified {specialist}' line. Placeholders for contact details.",
                    "nmc_notes": "Class B factual information only: no superlatives, success rates, offers, urgency or doctor names.",
                    "built_from": {"keyword_source": kws[0], "trend_signal": _signal(row), "social_insight": _clip(insights[w % len(insights)]) if insights else ""}})
    return out


def _signal(row: dict | None) -> str:
    return f"{row['keyword']} {row['direction']} {row['change_pct']:+.0f}%" if row and row.get("change_pct") is not None else ""


def _clip(s: str, n: int = 140) -> str:
    return s if len(s) <= n else s[:n - 1].rstrip() + "..."


_FUNNEL_THEMES = {
    "TOFU": [("Awareness: the basics", "{kw}: what it is and when to get checked"), ("Myths and facts", "Myths and facts about {kw}"),
             ("Causes and tests", "{kw} in {place}: common causes and the tests that help")],
    "MOFU": [("Choosing well", "How to compare centres for {kw}: what to look at"), ("What to expect", "{kw}: what each step involves and what to expect"),
             ("Questions to ask", "Questions to ask a specialist about {kw}"), ("Costs explained", "{kw}: what an itemised estimate should cover")],
    "BOFU": [("Your first consultation", "Planning your first consultation for {kw} in {place}"), ("What to bring", "{kw}: reports and documents to bring to a first visit"),
             ("How to start", "How to begin: counselling, estimate and follow-ups for {kw}")],
}
_FUNNEL_GOAL = {"TOFU": "Awareness: help people in {place} understand the topic in plain language so they can ask better questions.",
                "MOFU": "Consideration: help people in {place} weigh their options and know what to expect, with facts only.",
                "BOFU": "Decision: explain how to take the first step, with facts only (no offers or urgency)."}


def _funnel_order(n_slots: int, greetings: int, mix: dict[str, int]) -> list[str]:
    """Stages for the non-greeting slots, spread through the month; greetings count as TOFU."""
    q = quotas(n_slots, mix)
    q["TOFU"] = max(0, q["TOFU"] - greetings)
    short = (n_slots - greetings) - sum(q.values())
    while short > 0:  # greetings took more than TOFU's share: the rest comes off the biggest other stages
        q[max(("MOFU", "BOFU", "TOFU"), key=lambda f: q[f])] += 1
        short -= 1
    while short < 0:
        q[max(FUNNELS, key=lambda f: q[f])] -= 1
        short += 1
    return [t["funnel"] for t in interleave([{"funnel": f} for f in FUNNELS for _ in range(q[f])])]


def _lead_event(events: list[dict], day: str) -> dict | None:
    best, gap = None, 8
    for e in events:
        g = abs(int(e["date"][8:10]) - int(day[8:10]))
        if e["date"][:7] == day[:7] and g < gap:
            best, gap = e, g
    return best


async def build_campaign(settings: Settings, territory: Territory, month: str, channel: str, per_week: int,
                         regional: dict[str, Any], keywords: list[dict[str, Any]], questions: list[str] | None = None,
                         topic: str = "IVF and fertility care", client: Any = None, *, keyword_origin: str = "auto",
                         trends: dict[str, Any] | None = None, trends_error: str | None = None,
                         social: dict[str, Any] | None = None, mix: dict[str, int] | None = None) -> dict[str, Any]:
    if channel not in CAMPAIGN_CHANNELS:
        raise ValueError(f"unknown channel {channel}")
    mix = mix or dict(DEFAULT_MIX)
    info = CAMPAIGN_CHANNELS[channel]
    start, end = month_dates(month)
    last = int(end[-2:])
    weeks = 5 if last > 28 else 4
    kw_list = _compact_keywords(keywords)
    trend_rows = compact_trends(trends)
    social_in = compact_social(social, questions)
    if not trend_rows:
        trends_error = trends_error or "no Google Trends data"
    ctx, term = _ctx(territory), _term(topic)
    place, brand = ctx["place"], settings.brand_name or "[INSTITUTION NAME]"
    specialist = getattr(settings, "specialist", None) or "doctor"
    pool = list(dict.fromkeys(k for k in (re.sub(r"\s\[[^\]]*\]$", "", s) for s in kw_list) if not nmc_flags(k)))
    pool = pool or [f"{term.lower()} in {place.lower()}"]
    rows = sorted(trend_rows, key=lambda r: -(r.get("change_pct") or 0))
    insights = [_clip(_text(x)) for x in social_in.get("pain_points", []) + social_in.get("open_questions", []) + social_in.get("trending_topics", [])]
    ask = [q for q in map(_text, social_in.get("open_questions", [])) if q and not nmc_flags(q)]
    events = (regional.get("brief") or {}).get("events", [])
    langs = ctx["langs"]

    if channel == "google_ads":
        groups = _ads(ctx, brand, term, topic, pool, weeks, start, rows, insights, specialist)
        slots = [{"date": f"{month}-{min(1 + 7 * g['week'] - 7, last):02d}", "week": g["week"], "format": "Ad group", "title": f"Landing page: {g['name']}",
                  "theme": g["theme"], "target_keyword": re.sub(r'[\[\]"]', "", g["keywords"][0]), "regional_hook": f"Searches from {place} and nearby districts",
                  "why_now": f"Ad group for week {g['week']}; {'rising terms go earlier.' if g['week'] == 1 else 'keeps spend steady across the month.'}",
                  "nmc_class": "B", "language": f"{langs['primary']} and English", "built_from": g["built_from"],
                  "deliverable": _deliverable("Ad group", term, place, brand, specialist, "B", g["theme"], g["keywords"][:2], [],
                                              [f"Keyword research: {g['keywords'][0]}"], langs["primary"])} for g in groups]
        plan_items, ad_groups = slots, groups
    else:
        n = per_week * weeks
        slots = []
        for i in range(n):
            w, j = divmod(i, per_week)
            slots.append({"week": w + 1, "day": min(1 + 7 * w + (j * 7) // per_week, last), "greet": None})
        if channel != "blog":  # festival and national-day greetings are Class C slots on their own date
            greetings = [e for e in events if e["type"] in ("festival", "national_day") and e["date"][:7] == month and e["impact"] in ("high", "medium")]
            greetings.sort(key=lambda e: (e["impact"] != "high", e["date"]))
            for e in greetings[:2]:
                day = int(e["date"][8:10])
                free = [s for s in slots if not s["greet"]]
                if free:
                    s = min(free, key=lambda s: abs(s["day"] - day))
                    s["greet"], s["day"] = e, day
        slots.sort(key=lambda s: s["day"])
        plan_items = []
        stages = _funnel_order(len(slots), sum(1 for s in slots if s["greet"]), mix)
        for i, s in enumerate(slots):
            date = f"{month}-{s['day']:02d}"
            fmts = info["formats"]
            if s["greet"]:
                e = s["greet"]
                fmt = {"instagram": "Static post", "youtube": "Short", "facebook": "Post", "gbp": "Update post"}.get(channel, fmts[0])
                plan_items.append({"date": date, "week": s["week"], "format": fmt, "funnel": "TOFU", "title": f"Warm wishes on {e['name']} from {brand}", "theme": "Festival greeting",
                                   "target_keyword": "", "regional_hook": f"{e['name']} in {place}", "why_now": f"{e['name']} falls on {date[8:]} {cal.month_name[int(month[5:])]}{' (verify date)' if e['verify'] else ''}.",
                                   "nmc_class": "C", "language": f"{langs['primary']} greeting with a local-language line; English caption",
                                   "built_from": {"keyword_source": "", "trend_signal": "", "social_insight": ""},
                                   "deliverable": _deliverable(fmt, term, place, brand, specialist, "C", e["name"], [], [], [f"Regional research: {e['name']} ({e['impact']} impact)"], langs["primary"])})
                continue
            kw = _cyc(pool, i, channel, month, "kw")
            row = next((r for r in rows if r["keyword"] in kw.lower() or kw.lower() in r["keyword"]), None) or (rows[i % len(rows)] if rows else None)
            insight = insights[i % len(insights)] if insights else ""
            stage = stages.pop(0) if stages else "TOFU"
            cls = "B" if stage == "BOFU" and i % 2 == 0 else "A"
            fmt = fmts[(i + _n(channel, "fmt")) % len(fmts)]
            theme, tmpl = _cyc(_FUNNEL_THEMES[stage], i, channel, month, stage)
            if cls == "B":
                title, theme = f"{brand} {place}: facilities, services and timings", "Institutional information"
            else:
                title = tmpl.format(kw=_title(kw), place=place)
            near = _lead_event(events, date)
            hook = f"{near['name']} ({near['date'][5:10]})" if near else _cyc(ctx["hooks"], i, place)
            why = (f"Search interest in '{row['keyword']}' is {row['direction']} over the last 3 months, so it is placed "
                   f"{'early' if row['direction'] == 'rising' else 'mid-month'}." if row and row.get("change_pct") is not None
                   else f"Fits the {cal.month_name[int(month[5:])]} season in {place}.")
            qs = ask[i % len(ask):][:2] + ask[:max(0, 2 - len(ask[i % len(ask):][:2]))] if ask else []
            ev = [f"Keyword research: '{kw}'"] + ([f"Google Trends: '{row['keyword']}' is {row['direction']}"] if row else []) + ([f"Social listening: {insight}"] if insight else []) \
                + ([f"Regional research: {near['name']}"] if near else [])
            plan_items.append({"date": date, "week": s["week"], "format": fmt, "funnel": stage, "title": title, "theme": theme, "target_keyword": kw, "regional_hook": hook,
                               "why_now": why, "nmc_class": cls, "language": f"{langs['primary']} with simple Hinglish" if ctx["raj"] else langs["primary"],
                               "built_from": {"keyword_source": kw, "trend_signal": _signal(row), "social_insight": insight},
                               "deliverable": _deliverable(fmt, term, place, brand, specialist, cls, theme, [kw], qs, ev, langs["primary"])})
        ad_groups = []

    plan = {"strategy": {
        "objective": f"Raise plain-language awareness of {term} in {place} through {info['label']} content that stays within NMC rules; no promotional claims.",
        "audience": f"Adults and family decision makers in {place} and nearby districts who search in Hindi and English.",
        "regional_hook": "; ".join(ctx["hooks"][:2]), "language_plan": f"{langs['primary']} first, simple Hinglish where natural, English captions. {langs['tone_notes']}",
        "tone": "Warm, respectful, factual and family-inclusive. No fear, urgency or promises.",
        "key_themes": ["Process explained simply", "Myths and facts", "Questions to ask a specialist", "Family conversations", "Local festivals (wishes only)"],
        "posting_guidance": f"{per_week} slot(s) per week; rising search topics early in the month, festival greetings on their dates, evenings for Hindi audiences.",
        "measurement": ["Reach and saves", "Shares and comments answering real questions", "Profile visits and direction requests", "Qualified enquiries logged by the front desk"]},
        "items": plan_items, "ad_groups": ad_groups}
    plan["items"].sort(key=lambda i: i["date"])
    funnel = apply_funnels(plan, mix)
    for it in plan["items"]:
        if it["nmc_class"] != "C":
            it["deliverable"]["objective"] = _FUNNEL_GOAL[it["funnel"]].format(place=place)
    copy = [{k: v for k, v in i.items() if k != "built_from"} for i in plan["items"]]
    return {
        "territory": territory.to_dict(), "month": month, "channel": channel, "channel_label": info["label"], "plan": plan,
        "funnel": funnel, "mix": mix, "auto_check": post_check({"items": copy, "strategy": plan["strategy"]}),
        "ads_check": check_ads(plan["ad_groups"]),
        "source_check": check_sources(plan, kw_list, trend_rows, social_in, trends_error),
        "data_used": {"keywords": len(kw_list), "keyword_origin": keyword_origin, "trends": len(trend_rows),
                      "trends_error": None if trend_rows else trends_error,
                      "trends_geo": trends.get("geo") if trend_rows and trends else None,
                      "social_questions": len(social_in.get("open_questions", [])), "pain_points": len(social_in.get("pain_points", [])),
                      "trending_topics": len(social_in.get("trending_topics", [])),
                      "social_run": social_in.get("run") or None, "social_run_at": social_in.get("run_at") or None},
        "model": MODEL, "usage": dict(_USAGE),
    }


def _deliverable(fmt: str, term: str, place: str, brand: str, specialist: str, cls: str, theme: str, kws: list[str], qs: list[str],
                 evidence: list[str], lang: str) -> dict[str, Any]:
    ai = "Add the on-artwork mark 'AI-generated image' (or 'AI-generated / AI-assisted content') and 'AI-assisted content' in the caption."
    if cls == "C":
        return {"objective": f"Send warm wishes for {theme} to the community in {place}; nothing else.", "key_messages": [f"Warm wishes on {theme}.", "Health and happiness to every family."],
                "questions_to_answer": [], "outline": ["Greeting artwork with the festival name spelled correctly", f"Caption: wishes in {lang} and English, signed {brand}"],
                "must_include": [f"Institution name: {brand}", "Correct festival name and spelling", "'AI-assisted content' in the caption if AI-made"],
                "avoid": ["Any offer, CTA, service list or booking contact (Cl. 8.2 v)", "Medical visuals combined with deity imagery", "Doctor names"],
                "visual_direction": f"1080x1350 festive artwork with regional motifs (diya, rangoli, flowers, folk art), high contrast, no real faces, [Approved logo] box. {ai}",
                "allowed_cta": "None. Wishes only.", "evidence": evidence, "kpis": ["Reach", "Shares", "Positive comments"]}
    cta = ("[INSTITUTION CONTACT / ADDRESS - to be supplied by the institution]" if cls == "B"
           else f"No booking CTA. Close with: 'For advice about your situation, consult a qualified {specialist}.'")
    return {"objective": (f"Give factual information about {brand} in {place}: location, services and timings." if cls == "B"
                          else f"Help people in {place} understand {theme.lower()} in plain language so they can ask better questions."),
            "key_messages": [f"{term} is a medical process that differs for each person.", "Outcomes vary by individual; a qualified specialist can advise on your situation.",
                             f"Information here is general and educational."],
            "questions_to_answer": qs or [f"What should I ask a {specialist} about {kws[0] if kws else term}?", "Who should attend the first appointment?"],
            "outline": _outline(fmt, place),
            "must_include": [f"Institution name: {brand}", "[PLACEHOLDER] for any fact the institution must supply (address, timings, services)",
                             "General, verifiable facts with a public source (WHO / ICMR / MoHFW)", "'AI-assisted content' in the caption",
                             f"Local touch: {place}"],
            "avoid": ["Superlatives, guarantees or success rates", "Testimonials, patient stories, before/after", "Offers, discounts or urgency", "Doctor-centric booking CTAs",
                      "Sex-selection cues or donor / surrogate solicitation"],
            "visual_direction": f"Calm, warm palette with {place} cues (lake, architecture, folk art); illustration over photos; no real faces; [Approved logo] box. {ai}",
            "allowed_cta": cta, "evidence": evidence, "kpis": ["Reach and saves", "Shares", "Comments answering the audience questions", "Profile visits"]}


# ---------------------------------------------------------------- deliverable brief

_HINDI_HOOKS = [("\u0905\u0938\u0932\u0940 \u091c\u093e\u0928\u0915\u093e\u0930\u0940 \u0938\u0947 \u0936\u0941\u0930\u0942\u0906\u0924 \u0915\u0930\u0947\u0902\u0964", "Start with reliable information."),
                ("\u092a\u0939\u0932\u0947 \u0938\u0935\u093e\u0932 \u092a\u0942\u091b\u0947\u0902, \u092b\u093f\u0930 \u0905\u092a\u0928\u093e \u092b\u0948\u0938\u0932\u093e \u0932\u0947\u0902\u0964", "Ask questions first, then decide."),
                ("\u0906\u092a \u0905\u0915\u0947\u0932\u0947 \u0928\u0939\u0940\u0902 \u0939\u0948\u0902, \u092a\u0930\u093f\u0935\u093e\u0930 \u0915\u0947 \u0938\u093e\u0925 \u0938\u092e\u091d\u0947\u0902\u0964", "You are not alone; understand it together with your family.")]


_HI_LINES = {
    "intro": ("आज हम आसान भाषा में समझेंगे।", "Today we will understand it in simple language."),
    "facts": ("हर व्यक्ति की स्थिति अलग होती है।", "Every person's situation is different."),
    "ask": ("अपने विशेषज्ञ से सवाल पूछना ना भूलें।", "Do not forget to ask your specialist your questions."),
    "close": ("अपनी स्थिति के लिए योग्य विशेषज्ञ से सलाह लें।", "For your situation, consult a qualified specialist."),
}


def _vo(english: str, hindi: bool, key: str) -> str:
    """Voiceover line: Devanagari with an English back-translation when the brief language is regional."""
    if not hindi:
        return english
    deva, back = _HI_LINES[key]
    return f"{deva} (English: {back})"


def _draft(fmt: str, term: str, place: str, brand: str, specialist: str, cls: str, title: str, kw: str, hindi: bool,
           cta: str, ev: dict, hashtags: list[str]) -> dict[str, Any]:
    """Dummy script beats and creative copy for one format; NMC-safe wording only."""
    tags = " ".join(hashtags[:4])
    if cls == "C":
        name = ev.get("name") or "this festival"
        wish = f"Warm wishes on {name} to every family in {place}. Health and happiness to all. - {brand}"
        beats = [{"scene": "Slide 1 Greeting", "voiceover": "", "on_screen_text": f"Happy {name}", "visual": f"Festive motifs of {place} (diya, rangoli, flowers); [Approved logo] box; no faces"}]
        return {"script": beats, "creative": {"headline": f"Happy {name}", "body_copy": f"{wish}\n\nAI-assisted content {tags}".strip(),
                "cta_line": "None. Wishes only.", "slides": [], "image_prompt": f"Illustration of festive {place} folk-art motifs, diya and flowers, warm colours, no people, no faces, no pink or blue gender cues, small text 'AI-generated image' at the bottom edge, 4:5"}}
    k = kw.lower()
    close = f"For advice about your situation, consult a qualified {specialist}."
    body = (f"{title}\n\n{term} looks different for every person. Here is a plain-language overview of {k} for families in {place}: what the process involves, "
            f"what to ask at a first visit and where reliable public information is found (WHO, ICMR, MoHFW). Outcomes vary by individual.\n\n{close}\n\nAI-assisted content {tags}").strip()
    image = (f"Soft illustration for '{title}' with {place} cues (lake, architecture, folk-art border), warm calm palette, abstract hands holding a notebook, no real faces, "
             "no logos (leave an empty [Approved logo] box), no pink or blue gender cues, high-contrast space for a headline, small text 'AI-generated image' on the artwork, 4:5")
    creative = {"headline": title, "body_copy": body, "cta_line": cta, "image_prompt": image, "slides": []}
    if fmt in ("Reel", "Short"):
        beats = [("0-3s Hook", f"Thinking about {term}? Start with the right questions.", "key", f"Start with the right questions", "Close-up of a notebook and pen, illustrated"),
                 ("3-10s Context", f"{term} is a medical process, and it is different for every person.", "facts", f"{_title(k)}: the basics", f"Simple {place} skyline illustration"),
                 ("10-20s Explain", f"Here is the general picture of {k}, in plain steps, from public health sources.", "intro", "Plain steps, no promises", "Animated step icons"),
                 ("20-30s Ask", f"Write down your questions before the first visit and bring them with you.", "ask", "Write your questions", "Hand-drawn checklist animation"),
                 ("30-38s Close", close, "close", "Consult a qualified specialist", "[Approved logo] box; 'AI-generated / AI-assisted content' mark")]
        script = [{"scene": s, "voiceover": _vo(vo, hindi, key) if key != "key" else _vo(vo, hindi, "intro"), "on_screen_text": o, "visual": v} for s, vo, key, o, v in beats]
        creative["body_copy"] = body.replace(f"{title}\n\n", "", 1)
    elif fmt in ("Carousel", "Awareness post"):
        titles = [("Cover", title, f"A plain guide for families in {place}"),
                  ("What it is", f"What is {k}?", "A short, general explanation in plain words."),
                  ("The steps", "How it usually works", "General steps; your specialist explains what applies to you."),
                  ("Your questions", "Questions to ask", f"Write down questions for your {specialist} before the visit."),
                  ("Sources", "Where to read more", "WHO, ICMR and MoHFW publish reliable public information."),
                  ("Close", "Every person is different", close)]
        creative["slides"] = [{"slide": f"Slide {i + 1}", "headline": h, "text": t} for i, (_, h, t) in enumerate(titles)]
        script = [{"scene": f"Slide {i + 1} {n}", "voiceover": "", "on_screen_text": f"{h.rstrip('?.')}. {t}", "visual": "Illustrated, warm palette, large high-contrast text, 'AI-generated image' mark"} for i, (n, h, t) in enumerate(titles)]
    elif fmt == "Long video":
        chapters = [("0:00-0:45 Intro", f"Welcome. In this video we explain {k} in plain language.", "intro", "Introduction"),
                    ("0:45-3:00 The basics", f"{term} is a medical process that is different for each person.", "facts", "The basics"),
                    ("3:00-6:00 What to expect", f"A general walk-through of what a first visit about {k} involves.", "intro", "What to expect"),
                    ("6:00-8:00 Questions to ask", "Questions worth writing down before you meet your specialist.", "ask", "Questions to ask"),
                    ("8:00-9:00 Close", close, "close", "Consult a qualified specialist")]
        script = [{"scene": s, "voiceover": _vo(vo, hindi, key), "on_screen_text": o, "visual": "Illustrated explainer; no real faces; AI source mark in the corner"} for s, vo, key, o in chapters]
    else:
        script = [{"scene": "Headline", "voiceover": "", "on_screen_text": title, "visual": "Calm illustration with " + place + " cues"},
                  {"scene": "Body copy", "voiceover": "", "on_screen_text": f"{term} looks different for every person. Outcomes vary by individual.", "visual": "Supporting line over the artwork"},
                  {"scene": "Caption", "voiceover": "", "on_screen_text": close + " AI-assisted content", "visual": "[Approved logo] box; 'AI-generated image' mark"}]
    return {"script": script, "creative": creative}


async def generate_content(settings: Settings, item: dict[str, Any], *, month: str | None, region: str | None, country: str = "in",
                           language: str | None = None, client: Any = None) -> dict[str, Any]:
    brand = settings.brand_name or "[INSTITUTION NAME]"
    specialist = getattr(settings, "specialist", None) or "doctor"
    term = _term(getattr(settings, "specialty", None) or "IVF")
    place = (region or "your city").strip()
    kw, fmt = item.get("keyword") or term, item.get("format", "Post")
    ev = item.get("event") or {}
    lang = language or ("Hindi" if country.lower() == "in" else "English")
    flags = nmc_flags(kw)
    cls = "C" if ev.get("kind") in ("festival", "national") else "A"
    if cls == "A" and re.search(r"\b(near me|centre|center|clinic|hospital)\b", kw, re.I):
        cls = "B"
    title = item.get("title") or (f"Warm wishes on {ev.get('name')}" if cls == "C" else safe_angle(kw, region) or f"{_title(kw)}: what to know")
    if cls != "C" and (nmc_flags(title) or flags):
        title = safe_angle(kw, region) or f"{_title(_strip(kw))}: what to expect"
    d = _deliverable(fmt, term, place, brand, specialist, cls, title, [_strip(kw) if flags else kw], [], [f"Keyword: {_strip(kw) if flags else kw}"], lang)
    hindi = lang.lower().startswith("hindi") or "rajasthan" in lang.lower()
    hooks = [{"english": h, "regional": _HINDI_HOOKS[i][0] if hindi else "", "back_translation": _HINDI_HOOKS[i][1] if hindi else ""}
             for i, h in enumerate([f"Thinking about {term}? Start with the right questions.", f"{term} in {place}: the process, step by step.",
                                    "You do not have to work this out alone. Start with the basics."])]
    if cls == "C":
        hooks = [{"english": f"Warm wishes on {ev.get('name', 'this festival')} to all families in {place}.", "regional": "", "back_translation": ""}]
    outline = [{"part": o.split(" ", 1)[0] if re.match(r"^[\d:\-s]+$", o.split(" ", 1)[0]) else f"Part {i + 1}",
                "purpose": o.split(" ", 1)[1] if re.match(r"^[\d:\-s]+$", o.split(" ", 1)[0]) else o,
                "points": [f"Plain wording about {_strip(kw) if flags else kw}", "General, verifiable facts only"] if cls != "C" else ["Wishes only"],
                "approx_length": o.split(" ", 1)[0] if re.match(r"^[\d:\-s]+$", o.split(" ", 1)[0]) else "short"}
               for i, o in enumerate(d["outline"])]
    ck = lambda c, s, cl: {"check": c, "status": s, "clause": cl}
    content = {
        "content_class": cls, "title": title, "objective": d["objective"],
        "audience": f"Adults and family decision makers in {place}", "regional_angle": f"{place}: local festivals, seasons and language",
        "language_plan": f"{lang} first with simple Hinglish; English caption; correct local spelling of festival names.",
        "hook_options": hooks, "key_messages": d["key_messages"], "questions_to_answer": d["questions_to_answer"], "outline": outline,
        "must_include": d["must_include"], "avoid": d["avoid"],
        "visual_direction": {"canvas": "1080x1350 (4:5) unless the format guide says otherwise", "look_and_feel": "Warm, calm and respectful; high contrast; text height at least 2.5 percent of image height",
                             "motifs": [f"{place} landmarks or lakes", "Regional folk art patterns", "Diya or flowers for greetings"],
                             "exclusions": ["Real faces", "Redrawn logos (use an [Approved logo] box)", "Pink / blue gender cues", "Deity imagery with medical visuals"],
                             "ai_mark": "AI-generated image (or AI-generated / AI-assisted content when text or layout is also AI-made)",
                             "alt_text": f"Illustration for {title}"[:120]},
        "caption_direction": f"Two or three plain sentences in {lang}, ending with 'AI-assisted content'. " + ("Wishes only." if cls == "C" else f"Include 'consult a qualified {specialist}'."),
        "hashtags": item.get("hashtags") or [f"#{term}", f"#{place.replace(' ', '')}", "#FertilityAwareness"], "allowed_cta": d["allowed_cta"],
        "sources_to_cite": [] if cls == "C" else [f"WHO: {_WHO}", f"MoHFW: {_MOHFW}", f"ICMR: {_ICMR}"],
        "kpis": d["kpis"],
        "compliance": {"verdict": "AMBER", "notes": (f"The keyword '{kw}' carries a claim pattern ({flags[0]['issue']}); the topic is kept and the angle rewritten. " if flags else "")
                       + "Placeholders and facts need institution sign-off.",
                       "checklist": [ck("No superlatives, guarantees or success-rate claims", "Pass", "8.1 iii, vi, ix"), ck("No testimonials, patient stories or before/after", "Pass", "6.2; 8.1 v"),
                                     ck("No offers, discounts or urgency", "Pass", "8.1 i, x"), ck("No doctor-centric CTA", "Pass" if cls != "B" else "N/A", "8.1 ii, 9.2"),
                                     ck("AI source mark on visuals and caption", "Pass", "7.2"), ck("Keyword claim check", "Flag" if flags else "Pass", "8.1"),
                                     ck("Facts general and verifiable; placeholders to be filled", "Flag", "8.3 i"),
                                     ck("No sex-selection cue or donor / surrogate solicitation", "Pass", "PC-PNDT; ART Act 2021")],
                       "human_approval": ["Fill [INSTITUTION NAME] and every [PLACEHOLDER]", "Confirm address, timings and services", "Compliance sign-off by a named reviewer"]
                       + (["Verify the festival date"] if ev.get("rule") or ev.get("verify") else [])}}
    content.update(_draft(fmt, term, place, brand, specialist, cls, title, _strip(kw) if flags else kw, hindi, d["allowed_cta"], ev, content["hashtags"]))
    hits = post_check(content)
    return {"content": content, "auto_check": hits, "model": MODEL, "usage": dict(_USAGE)}


def _strip(kw: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\b(best|top|leading|cheapest|free|painless|success rates?|\d+\s?%)\b", " ", kw, flags=re.I)).strip() or kw


# ---------------------------------------------------------------- install

def install() -> None:
    """Swap in the dummy functions in their source modules and in every module that imported them by name."""
    pairs = {"regional_brief": (regional_research, regional_brief), "build_campaign": (campaign, build_campaign),
             "campaign_trends": (campaign, campaign_trends), "generate_content": (scriptgen, generate_content)}
    originals = {name: getattr(mod, name) for name, (mod, _) in pairs.items()}
    for name, (mod, fn) in pairs.items():
        setattr(mod, name, fn)
    for module in list(sys.modules.values()):  # server.py and anything else that did `from ... import name`
        ns = getattr(module, "__dict__", None)
        if ns is None or module is sys.modules[__name__]:
            continue
        for name, (_, fn) in pairs.items():
            if ns.get(name) is originals[name]:
                ns[name] = fn
