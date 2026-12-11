"""Offline dummy-data mode: realistic made-up results for every module that needs the network or an API key.

install() monkeypatches the live functions (and the names server.py imported from them), so the real endpoints
return results in exactly the live shapes. Deterministic (hashlib-seeded), no network, nothing is written.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from . import analytics as _ga
from . import blogplans as _plans
from . import blogwriter as _writer
from . import publishers as _pub
from . import replies as _replies
from . import siteaudit as _audit
from . import youtube_account as _yt
from .scriptgen import post_check

BRAND = "Indira IVF"
PROPERTY = {"id": "412345678", "name": "Indira IVF - Dummy GA4", "account": "Indira IVF (dummy)"}
AUDIT_FILE = Path(__file__).resolve().parent.parent / "data" / "audits" / "68d64a225760.json"


def _n(*parts: Any, mod: int = 1000) -> int:
    """Deterministic number in [0, mod) from the parts."""
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16) % mod


def _pick(options: list[str], *seed: Any) -> str:
    return options[_n(*seed, mod=len(options))]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:70]


# ------------------------------------------------------------------ 1. blog topics

# (target keyword, title with {p} = place, angle). The keyword and title words differ per topic so none repeat another.
_BANK: dict[str, list[tuple[str, str, str]]] = {
    "TOFU": [
        ("signs of infertility", "Signs of infertility in women and men: what to notice", "Helps a worried reader tell normal variation from a pattern worth checking."),
        ("how long to try before seeing a fertility specialist", "How long should you try for a baby before seeing a fertility specialist?", "Gives clear timelines by age so couples stop waiting or worrying needlessly."),
        ("what is AMH test", "What is an AMH test and what does the number tell you?", "Explains ovarian reserve in plain words and what the result cannot predict."),
        ("PCOS and pregnancy", "PCOS and getting pregnant: what changes and what does not", "Separates common myths about PCOS from what doctors actually look at."),
        ("male infertility causes", "Male infertility causes: what a semen analysis looks for", "Brings men into the conversation without blame."),
        ("irregular periods and fertility", "Irregular periods and fertility: when to get checked", "Links cycle patterns to ovulation in simple terms."),
        ("what is IUI", "What is IUI and who is it usually suggested for?", "Walks through the procedure before any decision is needed."),
        ("endometriosis and conceiving", "Endometriosis and conceiving: how it affects fertility", "Explains pain, scans and treatment options without fear."),
        ("blocked fallopian tubes", "Blocked fallopian tubes: how they are found and treated", "Describes HSG and laparoscopy in plain language."),
        ("lifestyle changes for fertility", "Everyday habits that can affect fertility, and what the evidence says", "Honest about what helps and what is only advice passed around."),
        ("age and egg quality", "Age and egg quality: what changes after 35", "Calm explanation of timelines and testing."),
        ("what is ICSI", "What is ICSI and how does it differ from standard IVF?", "Makes a technical term understandable."),
        ("sperm count and motility", "Sperm count, motility and shape: reading a semen report", "Helps couples read the numbers on a lab report."),
        ("thyroid and fertility", "Thyroid problems and fertility: the tests to ask about", "Covers TSH and when to treat before trying."),
        ("unexplained infertility", "Unexplained infertility: what it means when tests come back normal", "Reassures and explains the next steps."),
        ("ovulation tracking", "Tracking ovulation at home: apps, strips and their limits", "Practical and honest about accuracy."),
        ("stress and fertility", "Stress and fertility: separating worry from fact", "Removes guilt that couples often carry."),
        ("fibroids and pregnancy", "Fibroids and pregnancy: which ones matter for conception", "Explains size and position in simple terms."),
        ("recurrent miscarriage", "Recurrent miscarriage: tests doctors usually suggest", "Gentle, factual overview of the work-up."),
        ("fertility diet", "Eating for fertility: a realistic Indian diet guide", "Local foods, no miracle claims."),
        ("what is a test tube baby", "What is a test tube baby? The process explained step by step", "A clear first look at IVF for people new to it."),
        ("vitamin D and fertility", "Vitamin D, folic acid and other supplements before pregnancy", "What to discuss with a doctor before buying anything."),
        ("fertility preservation", "Egg freezing: who considers it and what to know first", "Balanced overview with questions to ask."),
        ("varicocele and sperm health", "Varicocele and sperm health: when treatment is discussed", "Plain explanation for men and their partners."),
        ("hormone tests for fertility", "FSH, LH and estradiol: the hormone tests behind a fertility check", "Explains why timing in the cycle matters."),
        ("tubal factor and ectopic pregnancy", "Ectopic pregnancy and fertility: warning signs and recovery", "Safety first, with calm follow-up guidance."),
        ("semen analysis preparation", "Preparing for a semen analysis: abstinence, sample and timing", "Removes embarrassment with practical steps."),
        ("fertility after 40", "Trying for a baby after 40: options doctors talk through", "Realistic, respectful and free of promises."),
        ("adenomyosis and fertility", "Adenomyosis and fertility: symptoms, scans and treatment choices", "Explains an under-discussed condition."),
        ("antral follicle count", "Antral follicle count on a scan: what the number means", "Complements the AMH explainer with the scan view."),
    ],
    "MOFU": [
        ("how to choose an IVF centre", "How to choose an IVF centre in {p}: a checklist of questions", "A neutral checklist: lab standards, embryologist team, counselling, registration."),
        ("IVF cost in {p}", "IVF cost in {p}: what each line of an itemised estimate covers", "Explains cost lines without quoting prices."),
        ("IVF vs IUI", "IVF vs IUI: how doctors help couples decide", "Side-by-side comparison of the two treatments."),
        ("ART Act registration IVF clinic", "Is your IVF clinic registered? What the ART Act means for patients", "Teaches readers to verify registration themselves."),
        ("embryologist team questions", "What to ask about the embryology lab before you start IVF", "Gives readers the right lab questions."),
        ("IVF medicines cost", "IVF medicines: what is in the stimulation protocol and why costs vary", "Demystifies the injection plan."),
        ("fresh vs frozen embryo transfer", "Fresh vs frozen embryo transfer: how the choice is made", "Explains when doctors prefer each."),
        ("first fertility consultation questions", "Questions to ask at your first fertility consultation", "A printable question list."),
        ("second opinion IVF", "Getting a second opinion on IVF: how to ask and what to bring", "Respectful guidance on switching or confirming."),
        ("ICSI vs IVF which is needed", "ICSI or conventional IVF: what decides which one you need", "Links semen results to the method."),
        ("PGT testing explained", "PGT testing explained: what it can and cannot tell you", "Facts and limits of embryo testing."),
        ("IVF insurance coverage India", "IVF and health insurance in India: what is usually covered", "Helps families plan paperwork."),
        ("donor egg or sperm options", "Donor egg and donor sperm: the legal and counselling steps in India", "Explains consent and law calmly."),
        ("IVF protocol types", "Long, short and antagonist protocols: what the names mean", "Decodes jargon patients hear."),
        ("how many IVF cycles", "How many IVF cycles do couples usually plan for?", "Honest planning without promises."),
        ("IVF counselling support", "What good IVF counselling looks like for couples", "Describes the emotional support to expect."),
        ("travel for IVF treatment", "Travelling to {p} for IVF: planning visits, stays and follow-ups", "Practical help for out-of-town couples."),
        ("IVF stimulation monitoring scans", "Monitoring scans during IVF: how many visits to plan for", "Helps working couples plan leave."),
        ("laparoscopy before IVF", "Laparoscopy or hysteroscopy before IVF: when it is suggested", "Explains why a procedure may come first."),
        ("endometrial scratching evidence", "Endometrial scratching and add-ons: how to ask about the evidence", "Teaches readers to question add-ons."),
        ("IVF for PCOS patients", "IVF for PCOS: how stimulation is adjusted to lower risk", "Explains OHSS prevention in plain words."),
        ("sperm retrieval TESA", "TESA and micro-TESE: surgical sperm retrieval explained", "Reduces fear of a procedure."),
        ("frozen embryo storage", "Embryo freezing and storage: duration, consent and annual steps", "Covers paperwork and storage questions."),
        ("IVF and work leave", "IVF and your job: planning leave and talking to your employer", "Practical, kind advice."),
        ("natural cycle IVF", "Natural cycle and mild stimulation IVF: who might consider it", "Explains an alternative protocol."),
        ("comparing IVF clinic estimates", "Comparing two IVF estimates fairly: what to line up", "Gives readers a method to compare."),
        ("IVF husband role", "The partner's role in IVF: appointments, samples and support", "Includes partners in the story."),
        ("IVF success factors discuss with doctor", "What affects IVF outcomes: factors to discuss with your doctor", "Education without success statistics."),
        ("surrogacy law India", "Surrogacy in India: the legal rules in plain words", "Neutral legal overview."),
        ("IVF in {p} language support", "Finding IVF care in {p} in your own language", "Local, family-focused guidance."),
    ],
    "BOFU": [
        ("book IVF consultation {p}", "Booking an IVF consultation in {p}: what happens on the day", "Removes uncertainty about the first visit."),
        ("documents for first IVF visit", "Documents and reports to bring to your first IVF visit", "A simple checklist."),
        ("IVF estimate how shared", "How your IVF estimate is shared: itemised, written and explained", "Shows the transparency process."),
        ("IVF counselling session what to expect", "Your first counselling session: who sits with you and what is discussed", "Describes the session."),
        ("IVF treatment calendar", "Your IVF treatment calendar: how visits, scans and injections are planned", "Shows how follow-ups are organised."),
        ("fertility evaluation couples one day", "A couple's fertility evaluation: tests done at the first visit", "Explains the work-up in order."),
        ("IVF appointment preparation", "Preparing for your IVF appointment: questions, fasting and timing", "Short practical prep list."),
        ("online fertility consultation", "Online fertility consultation: what can and cannot be done remotely", "Explains video visits."),
        ("IVF centre visit timings {p}", "Visiting the {p} centre: timings, parking and who to ask for", "Pure factual logistics."),
        ("follow-up after embryo transfer", "After embryo transfer: the follow-up visits and the pregnancy test", "Sets expectations about the wait."),
        ("IVF payment process", "How payment works for an IVF cycle: stages, receipts and clarity", "Explains billing without prices."),
        ("IVF medicine delivery and injections", "Learning the IVF injections: how the nursing team teaches you", "Reduces fear of self-injection."),
        ("male partner semen sample visit", "The semen sample visit: privacy, timing and what to expect", "Practical, dignified guidance."),
        ("IVF cycle start day one", "Starting an IVF cycle: what day one looks like", "Describes the first day step by step."),
        ("fertility clinic helpline contact", "Reaching the fertility team between visits: calls, messages and urgent questions", "Explains communication channels."),
        ("egg retrieval day plan", "Egg retrieval day: arrival, procedure, recovery and going home", "Calms nerves with the day's order."),
        ("embryo transfer day plan", "Embryo transfer day: what to carry, what to expect, how long it takes", "A simple walkthrough."),
        ("IVF stay accommodation {p}", "Coming from out of town to {p}: where couples stay during treatment", "Local practical help."),
        ("IVF consent forms", "IVF consent forms explained: what you sign and why", "Transparent about paperwork."),
        ("fertility records transfer", "Bringing earlier fertility records: scans, reports and previous cycle summaries", "Helps continuity of care."),
        ("IVF patient rights", "Your rights as an IVF patient: information, privacy and consent", "Respects the patient."),
        ("fertility consultation language", "Speaking with the doctor in your language: interpreters and counsellors", "Accessibility for local families."),
        ("IVF day care procedure", "Day-care IVF procedures: how long you are at the centre", "Time planning."),
        ("IVF cycle cancellation reasons", "When an IVF cycle is paused or changed: the reasons doctors explain", "Honest and gentle."),
        ("fertility treatment couples visit together", "Visiting together: how couples are seen and counselled at the first appointment", "Explains joint and separate time."),
        ("pregnancy test after IVF", "The pregnancy test after IVF: blood test timing and next steps", "Clear timing guide."),
        ("IVF diet before procedures", "Eating and drinking before IVF procedures: fasting instructions", "Practical do and do not."),
        ("fertility check for newly married", "Fertility check for newly married couples: what it includes", "Simple entry-level consultation."),
        ("IVF centre in {p} address", "Finding the IVF centre in {p}: address, landmarks and entry", "Directions and facts."),
        ("scan reports for IVF", "Scans and reports during IVF: how you receive and keep them", "Records handling."),
    ],
}

_OUTLINE = {
    "TOFU": ["What is {k}?", "Why does it happen?", "Which tests are used to check it?", "What are the treatment options?",
             "When should you see a fertility specialist?", "What can you do at home while you wait?"],
    "MOFU": ["Why does {k} matter when comparing centres?", "What should you ask the clinic?", "What facts can you check yourself?",
             "How do the options differ?", "What does a fair comparison look like?", "How do you decide with your partner?"],
    "BOFU": ["What happens at your first visit?", "What should you bring?", "Who will you meet?", "How are costs and next steps explained?",
             "How do follow-ups work?", "How do you book?"],
}


async def _plan_topics(settings: Any, *, month: str, place: str, count: int, mix: dict[str, int],
                       searches: list[dict[str, Any]] | None = None, existing: list[str] | None = None,
                       trends: Any = None, social: Any = None, market: Any = None,
                       languages: list[str] | None = None, client: Any = None) -> list[dict[str, Any]]:
    place = (place or "").strip() or "India"
    city = place.split(",")[0].strip()
    want = _plans.quotas(count, mix)
    field = (getattr(settings, "specialty", "") or "").lower()
    out: list[dict[str, Any]] = []
    for funnel in _plans.FUNNELS:
        bank = sorted(_BANK[funnel], key=lambda b: _n(month, place, b[0]))
        made = 0
        for kw, title, angle in bank:
            if made >= max(want[funnel] * 2 + 2, 3 if want[funnel] else 0):
                break
            kw, title = kw.replace("{p}", city), title.replace("{p}", city)
            if any(_plans.is_duplicate(f"{title} {kw}", e) for e in (existing or [])):
                continue
            if field and "ivf" not in field and "fertil" not in field:  # other specialty: keep the topic frame, swap the field
                title, kw = title.replace("IVF", settings.specialty), kw.replace("IVF", settings.specialty)
            outline = [q.format(k=kw) for q in _OUTLINE[funnel]][: 4 + _n(kw, mod=3)]
            out.append({
                "funnel": funnel, "title": title, "local_title": "", "target_keyword": kw.lower(),
                "secondary_keywords": [f"{kw.lower()} {city.lower()}", f"{kw.lower()} cost" if funnel == "MOFU" else f"{kw.lower()} explained"],
                "search_intent": {"TOFU": "Informational: understanding a fertility problem", "MOFU": "Commercial: comparing options and centres",
                                  "BOFU": "Transactional: ready to book a consultation"}[funnel],
                "angle": angle, "outline": outline,
                "cta": {"TOFU": "Suggest speaking to a qualified fertility specialist for personal advice.",
                        "MOFU": "Invite the reader to bring their questions to a consultation.",
                        "BOFU": f"Factual booking line for the {city} centre with timings and phone from the clinic facts."}[funnel],
                "nmc_class": "B" if funnel == "BOFU" else "A",
                "built_from": {"keyword": kw.lower() if _n(kw, month, mod=2) else "", "trend": "ivf" if funnel == "MOFU" and _n(kw, mod=4) == 0 else "",
                               "social": "worried about cost and first visit" if funnel != "TOFU" and _n(kw, mod=3) == 0 else ""}})
            made += 1
    return out


# ------------------------------------------------------------------ 2. blog article

_DETAIL = [
    "Your doctor will usually start with a short history, then decide which tests are needed and in what order.",
    "Most couples find that writing questions down before the visit makes the appointment calmer and more useful.",
    "Results are read together with your age, cycle pattern and earlier reports, never one number alone.",
    "Ask the team to explain each step in plain words and to write the plan down so you can share it at home.",
    "Every body responds a little differently, so a plan that suits a friend may not suit you.",
    "Nothing here replaces a personal assessment, and no treatment can promise a particular result.",
]


def _para(topic: str, *seed: Any) -> str:
    first = (f"Short answer: {topic} depends on your age, your medical history and your test results, and your doctor "
             f"is the right person to put those together. A first conversation usually covers what you have already tried, "
             f"which reports you have, and what the next sensible step is, without any pressure to decide the same day.")
    rest = " ".join(_DETAIL[(_n(*seed, i, mod=len(_DETAIL)))] for i in range(2))
    return first + "\n\n" + rest


async def _write_blog(settings: Any, slot: dict[str, Any], context: dict[str, Any], *, refresh: bool = False,
                      client: Any = None, clinic_facts: str = "") -> dict[str, Any]:
    brand = getattr(settings, "brand_name", "") or BRAND
    title = next((str(slot[k]) for k in ("title", "headline", "topic", "h1", "keyword") if slot.get(k)), "Fertility care explained")
    kw = str(slot.get("target_keyword") or title).lower()
    funnel = slot.get("funnel") or "TOFU"
    place = (context.get("territory") or "").split(",")[0].strip() or "your city"
    outline = [q for q in (slot.get("outline") or []) if isinstance(q, str)] or [q.format(k=kw) for q in _OUTLINE.get(funnel, _OUTLINE["TOFU"])]
    outline = [q.rstrip("?") + "?" for q in outline][:6]
    intro = (f"If you are searching for answers about {kw}, you are probably holding a report, a friend's advice and a lot of questions "
             f"at the same time. This page puts the basics in order, in plain words, so you know what to ask next.\n\n"
             f"{brand} is a fertility care provider, and this guide is written for readers in {place} and nearby towns. "
             f"It is general education and does not replace advice from your own doctor.")
    sections = [f"## {q}\n\n{_para(kw, title, q)}" for q in outline]
    faq = [{"question": q, "answer": _para(kw, "faq", q).replace("Short answer: ", "").split("\n\n")[0]} for q in
           (outline[:3] + [f"Is {kw} the same for everyone?", "Who should I speak to first?"])[:5]]
    when = ("## When to see a fertility specialist?\n\nBook a consultation if you have been trying for a year without success "
            "(six months if you are over 35), if your periods are very irregular, or if you already know of a condition that "
            "affects fertility. Bring earlier reports; they save time.")
    close = "Take your questions to a consultation and ask the team to explain each step before you decide."
    if funnel == "BOFU":
        close = (f"To book, contact the {brand} centre in {place}" + (f" using the details below.\n\n{clinic_facts.strip()[:300]}" if clinic_facts.strip()
                 else " and ask the team for the visit timings."))
    body = "\n\n".join([intro, *sections, when,
                        "## Frequently asked questions\n\n" + "\n\n".join(f"### {f['question']}\n\n{f['answer']}" for f in faq),
                        close, "_AI-assisted content. Medically reviewed by Dr [NAME], [QUALIFICATIONS], Reg. No. [SMC/NMR NO.]._"])
    h1 = title.rstrip(".")
    article = {
        "meta_title": (h1 if len(h1) <= 57 else h1[:56].rsplit(" ", 1)[0]) + (" | " + brand if len(h1) <= 40 else ""),
        "meta_description": f"{h1}. Plain-language answers, tests and next steps from the {brand} team in {place}."[:154],
        "slug": _slug(kw), "h1": h1, "body_markdown": body, "faq": faq,
        "image": {"direction": f"A calm, well-lit consultation room with a couple speaking to a doctor; no faces in sharp focus. Topic: {kw}.",
                  "alt_text": f"Couple discussing {kw} with a fertility doctor"},
        "placeholders": ["Reg. No. [SMC/NMR NO.]"],
        "internal_links": [f"/blog/{_slug(o)}" for o in outline[:2]] + ["/book-appointment"],
        "compliance": {"verdict": "AMBER", "notes": "Dummy draft. A doctor must fill in the reviewer line and check the content before publishing."},
    }
    fmt = slot.get("format") or "Blog post"
    return {**article, "word_count": _writer.words(body), "style_check": _writer.style_tells(body), "revised": False,
            "nmc_check": post_check({"h1": h1, "body": body, "faq": faq}), "format": fmt, "date": slot.get("date"), "cached": False}


# ------------------------------------------------------------------ 3. site audit

def _fallback_audit() -> dict[str, Any]:
    area = lambda s: {"score": s, "passed": 8, "warnings": 1, "failed": 1, "skipped": 0}  # noqa: E731
    return {"site": "", "host": "", "audited_at": 0, "seconds": 3.1, "pages_crawled": 1, "max_pages": 25,
            "scores": {"seo": area(80), "geo": area(75), "agent": area(78)},
            "checks": [{"id": "title", "area": "seo", "title": "Page titles (30-60 characters)", "weight": 8, "status": "warn", "score": 0.6,
                        "detail": "1 of 1 pages has a long title.", "fix": "Keep titles to 30-60 characters.", "urls": [], "affected": 1}],
            "bots": [], "pages": [{"url": "", "status": 200, "title": "", "words": 900, "schema": ["Organization"], "seconds": 0.2, "error": None}],
            "speed": None, "llms_txt": "# Site\n", "robots_snippet": "User-agent: *\nAllow: /\n",
            "prefill": {"name": "", "url": "", "logo": "", "telephone": "", "sameAs": []}}


async def _audit_site(raw_url: str, max_pages: int = 25, *, transport: Any = None, pagespeed_key: str | None = None,
                      resolve: Any = None) -> dict[str, Any]:
    site = _audit.normalise_site(raw_url)  # still rejects malformed addresses, like the live audit
    host = re.sub(r"^https?://", "", site).split("/")[0]
    try:
        audit = json.loads(AUDIT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        audit = _fallback_audit()
    old_host = audit.get("host") or ""
    bare = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    text = json.dumps(audit, ensure_ascii=False)
    if old_host:
        text = text.replace(old_host, host).replace(bare(old_host), bare(host))
    name = (bare(host).split(".")[0] or host).replace("-", " ").title()
    audit = json.loads(text.replace("Indira IVF", name) if old_host else text)
    if old_host and audit.get("prefill"):
        audit["prefill"]["name"] = name
        audit["llms_txt"] = audit["llms_txt"].replace("Indira IVF", name)
        for p in audit.get("pages", []):
            p["title"] = p["title"].replace("Indira IVF", name)
    audit.update(site=site.rstrip("/"), host=host, max_pages=max(1, min(int(max_pages), 100)))
    audit["pages_crawled"] = min(len(audit["pages"]), audit["max_pages"])
    audit["pages"] = audit["pages"][: audit["pages_crawled"]]
    audit["audited_at"] = int(time.time())
    audit["seconds"] = round(2.5 + _n(host, "s", mod=40) / 10, 1)
    for area, s in audit["scores"].items():  # vary the scores per site, keep the live structure
        s["score"] = max(35, min(98, s["score"] + _n(host, area, mod=25) - 14))
    return audit


# ------------------------------------------------------------------ 4. Google Analytics

_PAGES = [("/", "Fertility Clinic: IVF, IUI and ICSI Treatment | Indira IVF", 9200), ("/blog/ivf-cost-in-india", "IVF cost in India: what an itemised estimate covers", 6400),
          ("/blog/spotting-after-embryo-transfer", "Spotting after embryo transfer: causes and when to call", 5100), ("/fertility-clinics/udaipur", "IVF centre in Udaipur", 3300),
          ("/blog/amh-test-normal-range", "AMH test: what the number means", 2900), ("/blog/pcos-and-pregnancy", "PCOS and pregnancy", 2500),
          ("/book-appointment", "Book an appointment | Indira IVF", 2100), ("/blog/iui-vs-ivf", "IUI vs IVF: how doctors decide", 1900),
          ("/blog/male-infertility-causes", "Male infertility causes", 1700), ("/blog/diet-after-embryo-transfer", "Diet after embryo transfer", 1500),
          ("/about-us", "About us | Indira IVF", 900), ("/contact-us", "Contact us | Indira IVF", 760)]
_SOURCES = [("google / organic", 0.58), ("(direct) / (none)", 0.16), ("facebook / paid", 0.09), ("google / cpc", 0.07), ("instagram / social", 0.04),
            ("youtube / social", 0.03), ("bing / organic", 0.015), ("chatgpt.com / referral", 0.012), ("perplexity.ai / referral", 0.006)]
_AI = [("chatgpt.com", 0.5), ("perplexity.ai", 0.22), ("gemini.google.com", 0.15), ("copilot.microsoft.com", 0.08), ("claude.ai", 0.05)]
_EVENTS = [("form_submit", 0.34), ("call_click", 0.30), ("whatsapp_click", 0.22), ("book_appointment", 0.14)]


def _report(self: Any, prop: str, days: int) -> dict[str, Any]:
    if days not in _ga.PERIODS:
        raise _ga.AnalyticsError(f"Choose one of {', '.join(map(str, _ga.PERIODS))} days.")
    j = lambda *s, spread=15: 1 + (_n(prop, days, *s, mod=spread * 2 + 1) - spread) / 100  # noqa: E731
    users = int(days * 430 * j("u")); sessions = int(users * 1.28); views = int(sessions * 2.1); keys = int(sessions * 0.034)
    before = lambda v, tag: int(v * (0.86 + _n(prop, days, tag, mod=21) / 100))  # noqa: E731
    scale = days / 28
    pages = [{"pagePath": p, "pageTitle": t, "screenPageViews": int(v * scale * j(p)), "activeUsers": int(v * scale * j(p) * 0.72),
              "keyEvents": int(v * scale * 0.02 * j(p, "k"))} for p, t, v in _PAGES]
    blogs = [r for r in pages if "/blog/" in r["pagePath"]]
    total_s = sessions
    sources = [{"sessionSourceMedium": s, "sessions": int(total_s * w * j(s)), "activeUsers": int(total_s * w * j(s) * 0.8),
                "keyEvents": int(keys * w * j(s, "k"))} for s, w in _SOURCES]
    ai_total = max(1, int(total_s * 0.011))
    ai = [{"sessionSource": s, "sessions": max(1, int(ai_total * w * j(s))), "keyEvents": int(ai_total * w * 0.04)} for s, w in _AI]
    events = [{"eventName": e, "keyEvents": int(keys * w * j(e))} for e, w in _EVENTS]
    now = {"activeUsers": users, "sessions": sessions, "screenPageViews": views, "keyEvents": keys, "engagementRate": round(0.58 + _n(prop, days, "e", mod=12) / 100, 4)}
    prev = {"activeUsers": before(users, "u"), "sessions": before(sessions, "s"), "screenPageViews": before(views, "v"), "keyEvents": before(keys, "k"),
            "engagementRate": round(now["engagementRate"] - 0.02 + _n(prop, days, "p", mod=5) / 100, 4)}
    return {"days": days, "totals": {"now": now, "before": prev}, "pages": pages, "sources": sources, "ai": ai, "key_events": events, "blogs": blogs}


def _account_status(self: Any) -> dict[str, Any]:
    return {"connected": True, "email": "dummy.analytics@example.com", "connected_at": "2026-11-01T09:00:00+00:00",
            "property_id": self._data.get("property_id") or PROPERTY["id"], "property_name": self._data.get("property_name") or PROPERTY["name"]}


# ------------------------------------------------------------------ 5. replies

_REPLY = [
    "Thank you for asking this. {topic} is common to wonder about, and the honest answer is that it depends on a few things: age, medical history and "
    "earlier test results. A fertility specialist can look at your own reports and explain what applies to you. Until then, please be wary of any single "
    "number or quick fix you read online.",
    "This worry is shared by many couples. In general, doctors start with simple tests for both partners (a hormone panel, a scan and a semen analysis) "
    "before suggesting any treatment, and the order depends on the individual. It is worth talking it over with a qualified fertility specialist who can "
    "see your reports.",
]


async def _draft_reply(settings: Any, item: dict[str, Any], *, client: Any = None) -> dict[str, Any]:
    brand = getattr(settings, "brand_name", "") or BRAND
    q = (item.get("question") or "your question").strip().rstrip("?")
    topic = q[:70].lower() if len(q) < 70 else "this"
    text = _pick(_REPLY, item.get("id"), q).format(topic=topic.capitalize())
    platform = item.get("platform", "")
    if platform in ("youtube", "instagram", "facebook"):
        text = text.split(". ", 2)[0] + ". " + "Please consult a qualified fertility specialist for advice on your own situation."
    text += f"\n\n- {brand} team (official account)"
    return {"reply": text, "language": "English", "content_class": "A",
            "compliance": {"verdict": "GREEN", "notes": ["Dummy draft: educational, no outcome claims, no offers."], "placeholders": []}}


async def _publish(settings: Any, target: Any, text: str, *, transport: Any = None) -> str | None:
    return f"https://example.com/dummy-reply/{_n(target.platform, target.ident, text, mod=10**8)}"


def _target_for(platform: str, source_url: str, graph_id: str | None = None) -> Any:
    real = _real["target_for"](platform, source_url, graph_id)
    if real is not None or platform not in ("reddit", "youtube", "facebook", "instagram"):
        return real
    return _pub.Target(platform=platform, kind="object", ident=graph_id or _slug(source_url) or "dummy")


# ------------------------------------------------------------------ install

_real: dict[str, Any] = {}
_done = False


def install() -> None:
    """Replace the live functions with dummy ones (idempotent). Call after `import server`."""
    global _done
    if not _real:
        _real["target_for"] = _pub.target_for
        _real["capabilities"] = _pub.capabilities
    caps_real = _real["capabilities"]
    def capabilities(settings: Any) -> dict[str, dict[str, Any]]:
        return {**caps_real(settings), **{p: {"auto": True, "reason": ""} for p in ("reddit", "youtube", "facebook", "instagram")}}

    srv = sys.modules.get("server")

    def patch(module: Any, name: str, value: Any) -> None:
        if module is not None and hasattr(module, name):
            setattr(module, name, value)

    for mod in (_plans, srv):
        patch(mod, "plan_topics", _plan_topics)
    patch(_writer, "write_blog", _write_blog)
    if srv is not None and hasattr(srv, "blogwriter"):
        patch(srv.blogwriter, "write_blog", _write_blog)
    for mod in (_audit, srv):
        patch(mod, "audit_site", _audit_site)
    # Google Analytics: a connected account with one property and a full report
    _ga.AnalyticsClient.report = _report
    _ga.AnalyticsClient.properties = lambda self: [dict(PROPERTY)]
    _ga.AnalyticsAccount.status = _account_status
    _ga.AnalyticsAccount.refresh_token = property(lambda self: "dummy-refresh-token")
    _ga.AnalyticsAccount.choose = lambda self, prop, name: self._data.update({"property_id": prop, "property_name": name})
    _ga.AnalyticsAccount.clear = lambda self: self._data.clear()
    _ga.AnalyticsAccount._write = lambda self: None
    for mod in (_yt, srv):
        patch(mod, "client_configured", lambda settings: True)
    # reply queue: drafting, posting and posting capabilities without network
    for mod in (_replies, srv):
        patch(mod, "draft_reply", _draft_reply)
        patch(mod, "capabilities", capabilities)
    patch(_pub, "capabilities", capabilities)
    _replies.publish = _publish
    _replies.target_for = _target_for
    _done = True
