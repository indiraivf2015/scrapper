"""A Claude skill file (SKILL.md) for one saved blog plan: the research, the 30-day funnel calendar, the writing
rules (a natural human voice, English and a local language such as Bengali) and the NMC advertising rules.

Give the file to Claude (Claude.ai Project, Claude Code skill, or paste it): asked for "day 7" or "the blog for
12 December", it writes that blog the way the plan intends. Everything that comes from research is data, quoted
as found; nothing here invents prices, statistics or doctor details.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

FUNNEL_TEXT = {
    "TOFU": ("Awareness", "Attract: symptoms, causes, tests, when to get checked."),
    "MOFU": ("Consideration", "Build trust: choosing a centre, costs explained, options compared, questions to ask."),
    "BOFU": ("Conversion", "Convert: first consultation, documents, counselling, estimates, how to book."),
}
LANG_NAMES = {"en": "English", "bn": "Bengali (বাংলা)", "hi": "Hindi (हिन्दी)", "mr": "Marathi (मराठी)",
              "gu": "Gujarati (ગુજરાતી)", "ta": "Tamil (தமிழ்)", "te": "Telugu (తెలుగు)", "kn": "Kannada (ಕನ್ನಡ)",
              "or": "Odia (ଓଡ଼ିଆ)", "as": "Assamese (অসমীয়া)", "pa": "Punjabi (ਪੰਜਾਬੀ)", "ml": "Malayalam (മലയാളം)"}
LOCAL_STYLE = {
    "bn": "Write standard colloquial Kolkata Bengali (চলিত ভাষা), the way an educated Bengali health writer writes for "
          "a newspaper's health page: warm, plain, respectful (আপনি). Avoid heavy Sanskritised words (use \"চিকিৎসা\", not "
          "\"চিকিৎসাপদ্ধতি\" chains) and avoid word-for-word translation from English. Keep terms people actually use in "
          "English as English in Bengali script or Roman where natural (আইভিএফ / IVF, আইইউআই / IUI, AMH, PCOS, ICSI). "
          "Use Bengali numerals or international numerals consistently in one article. Check spelling (যুক্তাক্ষর, "
          "ণত্ব-ষত্ব) before you finish.",
    "hi": "Write natural spoken-standard Hindi (बोलचाल की शुद्ध हिंदी), not translated Hindi; keep IVF, IUI, AMH as people say them.",
}

_FILLER = re.compile(r"\s+")


def _clean(text: Any) -> str:
    """One line of research text, safe for a Markdown table/list (no pipes or line breaks)."""
    return _FILLER.sub(" ", str(text or "")).replace("|", "/").strip()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "plan"


def skill_name(plan: dict[str, Any], project: dict[str, Any]) -> str:
    return _slug(f"{project.get('name') or 'brand'} blogs {plan.get('place') or 'india'} {plan['month']}")


def build_skill(plan: dict[str, Any], project: dict[str, Any]) -> str:
    brand = project.get("brand_name") or project.get("name") or "[INSTITUTION NAME]"
    site = project.get("website") or "[WEBSITE]"
    specialty = project.get("specialty") or "healthcare"
    specialist = project.get("specialist") or "doctor"
    place = plan.get("place") or "India"
    langs = plan.get("languages") or ["en"]
    local = [l for l in langs if l != "en"]
    lang_line = " and ".join(LANG_NAMES.get(l, l) for l in langs)
    research = plan.get("research") or {}
    market = (research.get("market") or {}).get("brief") or {}
    items = sorted(plan.get("items", []), key=lambda i: i["date"])
    month_label = date.fromisoformat(f"{plan['month']}-01").strftime("%B %Y")
    first, last = (items[0]["date"], items[-1]["date"]) if items else ("", "")

    L: list[str] = []
    add = L.append
    description = (f"Writes the {len(items)}-day {month_label} blog calendar for {brand} ({specialty}, {place}) in {lang_line}: "
                   f"TOFU/MOFU/BOFU topics from market research, Google searches, Trends and social listening. Use it when "
                   f"asked to write, draft or plan any blog from this calendar (\"write day 5\", \"the blog for "
                   f"{first or 'a date'}\"). Every piece must read as written by a person and follow the NMC advertising rules.")
    add("---")
    add(f"name: {skill_name(plan, project)}")
    add(f"description: {description[:1020]}")
    add("---")
    add("")
    add(f"# {brand} blog calendar: {place}, {month_label}")
    add("")
    add(f"You write website blogs for **{brand}** ({site}), a medical institution whose field is **{specialty}**, for readers "
        f"in **{place}**. This file holds the research, the {len(items)}-day calendar ({first} to {last}) and the rules. "
        f"When the user asks for a day, a date or a topic from the calendar, write that blog in **{lang_line}**, following "
        "every section below. If they ask for something outside the calendar, use the same research and rules.")
    add("")
    add("## How to answer a request")
    add("")
    add("1. Find the day in **The calendar** and read its funnel stage, keyword, angle and the questions it must answer.")
    add("2. Use the research sections for local detail and real worries. Do not invent facts, prices, statistics or names.")
    add(f"3. Write the English article, then {('the ' + ', '.join(LANG_NAMES.get(l, l) for l in local) + ' article') if local else 'nothing else'}"
        + (" written natively in that language (not translated line by line)" if local else "") + ".")
    add("4. Run the **Before you hand it over** checklist and fix anything it catches.")
    add("5. Return the output in the **Output format** at the end.")
    add("")

    # ------------------------------------------------------------------ research
    add("## The research behind this calendar")
    add("")
    src = plan.get("sources") or {}
    add(f"Collected on {(plan.get('created_at') or '')[:10]} for {place}: "
        + ", ".join(x for x in [
            "web market research (festivals, language, local context)" if market else "",
            f"{src.get('searches', 0)} live Google searches" if src.get("searches") else "",
            f"{src.get('keyword_research')} Keyword research keywords" if src.get("keyword_research") else "",
            f"Google Trends for {src.get('trends')} keywords" if src.get("trends") else "",
            f"social listening “{src.get('social_run')}”" if src.get("social_run") else "",
        ] if x) + ".")
    add("")
    if market:
        add("### The market and the people")
        add("")
        if market.get("territory_summary"):
            add(_clean(market["territory_summary"]))
            add("")
        lg = market.get("languages") or {}
        if lg:
            add(f"- **Language:** {_clean(lg.get('primary'))}"
                + (f"; also {', '.join(_clean(x) for x in lg.get('others', []))}" if lg.get("others") else "")
                + (f". Script: {_clean(lg.get('script'))}" if lg.get("script") else "") + ".")
            if lg.get("tone_notes"):
                add(f"- **Tone people use:** {_clean(lg['tone_notes'])}")
        for title, key in (("Audience", "audience_insights"), ("Culture", "cultural_nuances"), ("Season", "seasonal_context"),
                           ("Words people search locally", "local_search_terms"), ("Handle with care", "sensitivities")):
            vals = [_clean(x) for x in market.get(key) or [] if _clean(x)]
            if vals:
                add(f"- **{title}:** " + "; ".join(vals[:10]))
        hc = market.get("health_context") or []
        if hc:
            add("- **Health context (sourced):** " + "; ".join(f"{_clean(h.get('point'))} ({_clean(h.get('source'))})" for h in hc[:8]))
        add("")
        events = market.get("events") or []
        if events:
            add("### Dates and events this month")
            add("")
            add("Use an event only where it fits the topic naturally. Greetings are wishes only: no offer, service or booking line.")
            add("")
            add("| Date | Event | Impact | Angle you may use | Check date |")
            add("|---|---|---|---|---|")
            for e in sorted(events, key=lambda e: str(e.get("date"))):
                add(f"| {_clean(e.get('date'))} | {_clean(e.get('name'))} | {_clean(e.get('impact'))} | "
                    f"{_clean(e.get('content_angle'))} | {'verify' if e.get('verify') else ''} |")
            add("")
    searches = research.get("searches") or []
    if searches:
        add("### What people type into Google")
        add("")
        add("Real autocomplete searches for this place (use them as keywords and headings, in natural grammar):")
        add("")
        add(", ".join(_clean(s.get("search")) for s in searches[:80]))
        add("")
    trends = research.get("trends") or []
    if trends:
        add("### Google Trends")
        add("")
        for t in trends[:12]:
            rising = ", ".join(_clean(r) for r in (t.get("rising_related_searches") or [])[:6])
            add(f"- **{_clean(t.get('keyword'))}:** {_clean(t.get('direction'))}"
                + (f" ({t.get('change_pct'):+}%)" if isinstance(t.get("change_pct"), (int, float)) else "")
                + (f"; rising searches: {rising}" if rising else ""))
        add("")
    social = research.get("social") or {}
    if social:
        add("### What people say online (social listening)")
        add("")
        add(f"From Google, YouTube, Instagram, Facebook, Reddit and Quora (“{_clean(social.get('run'))}”). "
            "These are the real worries to answer; never quote or name the people who wrote them.")
        add("")
        for title, key, n in (("Questions people ask", "open_questions", 25), ("Pain points and worries", "pain_points", 12),
                              ("Topics people talk about", "trending_topics", 15)):
            vals = [_clean(x if isinstance(x, str) else (x.get("question") or x.get("term") or x.get("title") or ""))
                    for x in social.get(key) or []]
            vals = [v for v in vals if v]
            if vals:
                add(f"**{title}:**")
                add("")
                add("\n".join(f"- {v[:220]}" for v in vals[:n]))
                add("")

    # ------------------------------------------------------------------ funnel + calendar
    add("## The funnel")
    add("")
    mix = plan.get("mix") or {}
    for f, (name, text) in FUNNEL_TEXT.items():
        n = sum(1 for i in items if i["funnel"] == f)
        add(f"- **{f} · {name}** ({n} blogs{f', {mix.get(f)}% of the plan' if mix.get(f) is not None else ''}): {text}")
    add("")
    add("Most weight is on MOFU and BOFU because those readers are deciding. MOFU builds trust with facts, never with "
        "success rates, rankings, reviews or testimonials (NMC). BOFU removes friction before a consultation and may end "
        "with a factual booking line.")
    add("")
    add("## The calendar")
    add("")
    has_local = any(i.get("local_title") for i in items)
    head = "| Day | Date | Stage | Title | " + ("Local title | " if has_local else "") + "Target keyword |"
    add(head)
    add("|" + "---|" * (head.count("|") - 1))
    for n, i in enumerate(items, 1):
        add(f"| {n} | {i['date']} | {i['funnel']} | {_clean(i['title'])} | "
            + (f"{_clean(i.get('local_title'))} | " if has_local else "") + f"{_clean(i['target_keyword'])} |")
    add("")
    add("### Each day in detail")
    add("")
    for n, i in enumerate(items, 1):
        add(f"#### Day {n} · {i['date']} · {i['funnel']}: {_clean(i['title'])}")
        add("")
        if i.get("local_title"):
            add(f"- **Local title:** {_clean(i['local_title'])}")
        add(f"- **Target keyword:** {_clean(i['target_keyword'])}"
            + (f" · also: {', '.join(_clean(k) for k in i.get('secondary_keywords', [])[:6])}" if i.get("secondary_keywords") else ""))
        if i.get("search_intent"):
            add(f"- **Reader:** {_clean(i['search_intent'])}")
        if i.get("angle"):
            add(f"- **Angle:** {_clean(i['angle'])}")
        if i.get("outline"):
            add("- **Questions it must answer (H2 headings):** " + " · ".join(_clean(o) for o in i["outline"]))
        if i.get("cta"):
            add(f"- **Closing line allowed:** {_clean(i['cta'])}")
        bf = i.get("built_from") or {}
        why = "; ".join(f"{k}: {_clean(v)}" for k, v in bf.items() if v)
        if why:
            add(f"- **Built from:** {why}")
        add("")

    # ------------------------------------------------------------------ writing rules
    add("## Write like a person, not a machine")
    add("")
    add(f"You are a careful, warm health writer on {brand}'s editorial team, explaining things to one reader.")
    add("")
    for rule in [
        "Open with the reader's real situation or question in one or two plain sentences. Never open with a definition, "
        "a statistic, or a sweeping line about the world or “today”.",
        "Vary rhythm: short sentences next to longer ones; an occasional one-line paragraph. Paragraphs of 2-4 sentences. "
        "Use “you” and contractions in English.",
        "Be concrete: name the actual test, step, week, what the reader will see or be asked, what to bring, what to ask. "
        "One specific detail beats three general ones.",
        f"Make it local where it fits: {place}, its season, festivals, language and how families there decide. No stereotypes.",
        "Indian English spelling (centre, colour, programme). Money only as [PLACEHOLDER]; never invent prices.",
        "Never use: delve, dive in / deep dive, navigate (a journey), embark, journey (more than once), realm, tapestry, "
        "testament, landscape, crucial, pivotal, paramount, vital role, plays a key role, seamless, robust, holistic, "
        "comprehensive guide, unlock, empower, elevate, leverage, foster, game-changer, cutting-edge, state-of-the-art, "
        "“in today's world”, “in this article”, “let's explore”, “it's important to note”, "
        "“rest assured”, “look no further”, “in conclusion”, “in summary”, “ultimately”.",
        "No sentences starting with Moreover, Furthermore, Additionally or Notably. No “it's not X, it's Y” or "
        "“not just X but Y”. No lists of three adjectives, no runs of rhetorical questions.",
        "At most two em dashes in a whole article. No exclamation marks, no emoji, bold only for up to three key terms. "
        "Headings in sentence case.",
        "Never claim personal experience (“I've seen”, “as a mother”) and never write patient stories, "
        "quotes or testimonials.",
    ]:
        add(f"- {rule}")
    add("")
    add("### Structure (built for Google, AI answers and voice search)")
    add("")
    add("- `# Title` then a short introduction (2-3 short paragraphs).")
    add("- `##` sections written as the questions people actually search (use the day's questions). Under each, FIRST a "
        "40-60-word paragraph that answers it completely, THEN the detail; steps as a numbered list.")
    add(f"- `## When to see a {specialist}`: specific signs or timelines, calm and practical.")
    add("- `## Frequently asked questions`: 4-6 `###` questions, each answered in 40-80 words.")
    add("- A short, kind closing paragraph ending with the day's allowed closing line only (no “in conclusion”).")
    add("- Last line: `_AI-assisted content. Medically reviewed by Dr [NAME], [QUALIFICATIONS], Reg. No. [SMC/NMR NO.]._`")
    add("- Length: 1,200-1,600 words in English. Meta title under 60 characters, meta description under 155.")
    add("")
    for l in local:
        add(f"### The {LANG_NAMES.get(l, l)} version")
        add("")
        add(f"Write it as a native {LANG_NAMES.get(l, l).split(' (')[0]} writer would for the same reader: same facts, headings "
            "and FAQ, but its own sentences, idioms and rhythm. Never translate line by line; never mix in English sentences. "
            + LOCAL_STYLE.get(l, "Use the everyday standard written form people in the place read."))
        add("")
        add("The “write like a person” rules apply here too: no stock phrases, no sweeping openings, no patient stories. "
            "Give a local-language meta title (under 60 characters) and meta description. Keep [PLACEHOLDERS] in English "
            "brackets so the team can find them.")
        add("")

    # ------------------------------------------------------------------ NMC
    add("## NMC rules (always; they outrank the topic and the keyword)")
    add("")
    add("Everything follows the NMC “Guidelines on Ethical Advertising and Public Communication by Hospitals/Medical "
        "Institutions and Registered Medical Practitioners” (Public Notice R-13014/01/2024-Ethics, 06-10-2026). If a "
        "topic or keyword invites a forbidden claim, keep the topic and write the compliant version.")
    add("")
    add("**Allowed content:** A) public-health education with no promotion of the practice; B) factual institutional "
        "information (name, address, services, facilities, charges as [PLACEHOLDER]) - the only kind that may carry the "
        "institution's contact or booking line; C) festival or health-day greetings: wishes only, no offer, CTA, services "
        "or booking contact.")
    add("")
    add("**Never write:**")
    add("")
    for rule in [
        "Superlatives or comparisons: best, No.1, leading, top, most trusted, highest, unmatched, guaranteed, 100%, painless, miracle.",
        "Success rates, pregnancy or live-birth percentages, patient or baby counts, outcome promises, hidden risks.",
        "Testimonials, patient stories or quotes, reviews, before/after, celebrity or influencer endorsement, “success baby” images.",
        "Offers, discounts, free consultations, EMI as an inducement, contests, “limited period”.",
        "Fear or urgency: “biological clock is ticking”, “before it's too late”.",
        "Doctor-centred booking pushes or self-promotion of a doctor; name no doctor unless supplied, and then add "
        "“Dr [NAME], [QUALIFICATIONS], Reg. No. [SMC/NMR NO.] - verify on NMR/SMC register”.",
        "Identifiable patient data, faces, scans, reports or embryo images of a real person (DPDP Act).",
        "Sex-selection or gender-preference hints, including pink-vs-blue (PC-PNDT Act).",
        "Asking for egg, sperm or embryo donors or surrogates (ART Act 2021, Surrogacy Act 2021).",
        "“Cures” for any condition (Drugs & Magic Remedies Act 1954); “NMC approved” or “NMC certified”.",
    ]:
        add(f"- {rule}")
    add("")
    add("**Always:** general, verifiable facts; “outcomes vary from person to person; talk to a qualified "
        f"{specialist}” where personal factors matter; [PLACEHOLDER] for any fact the institution must supply "
        "(prices, addresses, timings, doctor details) and list every placeholder at the end; images get the on-image mark "
        "“AI-generated image”, no real faces, no redrawn logos, alt text under 125 characters.")
    add("")

    # ------------------------------------------------------------------ check + output
    add("## Before you hand it over")
    add("")
    for c in [
        "Every NMC “never write” item is absent (search the text for best, top, guarantee, %, success, free, offer).",
        "None of the banned words or patterns from “Write like a person” appear, in any language version.",
        "The opening is about the reader, not a definition or a statistic.",
        "Each `##` question is answered in its first 40-60 words.",
        "Prices, addresses, timings and doctor details are [PLACEHOLDERS], all listed at the end.",
        "The funnel stage is right: TOFU educates, MOFU helps compare with facts, BOFU makes the next step easy.",
        "The local-language version reads as if written in that language from the start.",
    ]:
        add(f"- [ ] {c}")
    add("")
    add("## Output format")
    add("")
    add("Return Markdown in this order:")
    add("")
    add("1. `Day N · date · stage` and the target keyword.")
    add("2. **English:** meta title, meta description, URL slug, then the full article.")
    for l in local:
        add(f"3. **{LANG_NAMES.get(l, l)}:** meta title, meta description, then the full article.")
    add(f"{3 + len(local)}. **FAQ schema:** the FAQ questions and answers (English) as a JSON-LD `FAQPage` block.")
    add(f"{4 + len(local)}. **Featured image:** direction (no real faces, “AI-generated image” mark) and alt text.")
    add(f"{5 + len(local)}. **Fill in before publishing:** every [PLACEHOLDER] used.")
    add(f"{6 + len(local)}. **NMC check:** each rule above as Pass / Flag, with a one-line note for any Flag.")
    add("")
    add(f"_Generated by SEO Connect for {brand}. AI-assisted plan: verify event dates marked “verify” and get "
        "medical and compliance sign-off before publishing. Not legal advice or NMC approval._")
    return "\n".join(L).rstrip() + "\n"
