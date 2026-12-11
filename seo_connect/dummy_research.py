"""Offline dummy data for keyword research, social listening and AI questions/answers.

install() monkeypatches the real classes so the server endpoints return made-up results in exactly the
live shapes (built with the real helpers: KeywordEngine._collect_ideas, cluster_keywords, analysis.*).
Deterministic (seeded by a hash of the input), no network, no API keys.
"""

from __future__ import annotations

import hashlib
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from . import analysis, keywords as kw_mod
from .aggregator import Aggregator
from .answer_writer import MAX_BATCH
from .keywords import (ALL_GROUPS, FUNNEL, KeywordEngine, KeywordRequest, brand_of, cluster_keywords,
                       normalize)
from .manual_answers import answer_key
from .models import Record, SearchRequest
from .sources import SOURCE_REGISTRY
from .utils import utc_now_iso

WARNING = "Dummy data - not real search demand"
_IVF = re.compile(r"\b(ivf|iui|icsi|fertility|infertil\w*|embryo|pcos|surrogacy|egg freezing|sperm|amh|ovulation)\b", re.I)

LOCALITIES = {
    "udaipur": ["Hiran Magri", "Fatehpura", "City Palace", "Sector 14", "Bhupalpura", "Pratap Nagar", "Sukher",
                "Surajpole", "Chetak Circle", "Ambamata"],
    "jaipur": ["Malviya Nagar", "C Scheme", "Vaishali Nagar", "Mansarovar", "Jagatpura", "Tonk Road"],
    "delhi": ["Lajpat Nagar", "Dwarka", "Rohini", "Saket", "Janakpuri", "Pitampura"],
    "mumbai": ["Andheri", "Bandra", "Powai", "Thane", "Borivali", "Navi Mumbai"],
}
_IVF_TAILS = ["cost", "success rate", "process step by step", "side effects", "recovery time", "age limit", "package",
              "procedure", "vs iui", "risks", "treatment", "for pcos", "after 35", "diet", "medicines",
              "pain", "insurance cover", "days of rest", "what to expect", "when to start"]
_GEN_TAILS = ["guide", "for beginners", "benefits", "cost", "tips", "examples", "checklist", "tools", "course",
              "online", "mistakes", "2026", "step by step", "template", "pricing", "alternatives", "basics",
              "explained", "best practices", "free"]
# modifier -> suggestion patterns ({s} = seed)
_Q = {"are": ["are {s} safe", "are {s} worth it"], "can i": ["can i do {s} at home", "can i work during {s}"],
      "can": ["can {s} fail", "can {s} be repeated"], "how do": ["how do {s} work"],
      "how": ["how {s} works", "how long does {s} take", "how much does {s} cost", "how to prepare for {s}"],
      "should i": ["should i get {s}"], "should": ["should {s} be done early"],
      "what": ["what is {s}", "what is the process of {s}", "what to eat during {s}"],
      "when": ["when to start {s}", "when to take {s}"], "where are": ["where are {s} done"],
      "where is": ["where is {s} available"], "where": ["where to get {s}"],
      "which": ["which {s} is best", "which doctor for {s}"], "who": ["who needs {s}", "who can do {s}"],
      "why": ["why {s} fails", "why {s} is expensive"], "will": ["will {s} work"],
      "is": ["is {s} painful", "is {s} safe"], "does": ["does {s} hurt", "does {s} work"],
      "did": ["did {s} change in 2026"], "was": ["was {s} successful"]}


def _seed(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(str(p) for p in parts).lower().encode()).hexdigest()[:12], 16)


def _rng(*parts: Any) -> random.Random:
    return random.Random(_seed(*parts))


def _is_ivf(text: str) -> bool:
    return bool(_IVF.search(text))


# --------------------------------------------------------------------------------------- keywords

def _suggestions(seed: str, jobs: list[tuple[str, str, str]], request: KeywordRequest) -> list[list[str]]:
    rng = _rng("kw", seed, request.region, request.source)
    tails = _IVF_TAILS if _is_ivf(seed) else _GEN_TAILS
    region = normalize(request.region or "")
    places = next((v for k, v in LOCALITIES.items() if k in region), [])
    out: list[list[str]] = []
    for group, modifier, query in jobs:
        found: list[str] = []
        if group == "query":
            found = [f"{seed} {t}" for t in rng.sample(tails, 4)]
        elif group == "questions":
            found = [p.format(s=seed) for p in _Q.get(modifier, [])]
            found += [f"{p.format(s=seed)} {rng.choice(tails)}" for p in _Q.get(modifier, [])[:1]]
        elif group == "past":
            found = [p.format(s=seed) for p in _Q.get(modifier, [])]
        elif group == "local":
            r = region
            found = [f"{query} {rng.choice(tails)}" if rng.random() < 0.5 else query]
            if "near me" in modifier:
                found += [f"{seed} clinic near me", f"best {seed} centre near me"]
            elif places:
                found += [f"{seed} in {p.lower()} {r}" for p in rng.sample(places, 2)]
                found += [f"{seed} near {p.lower()} {r}" for p in rng.sample(places, 1)]
            else:
                found += [f"{query} {rng.choice(tails)}"]
        elif group == "alphabetical":
            if rng.random() < 0.55:
                found = [f"{query} {rng.choice(tails)}"[: 90]]
                if modifier.isalpha() and len(modifier) == 1 and query.startswith(seed):
                    found = [f"{seed} {modifier}{w[1:]}" for w in rng.sample(tails, 3) if w.startswith(modifier)] \
                            or [f"{seed} {w}" for w in tails if w.startswith(modifier)][:2]
        else:  # prepositions, comparisons
            if rng.random() < 0.85:
                found = [query] + [f"{query} {rng.choice(tails)}" for _ in range(rng.randint(0, 2))]
            if modifier in {"vs", "versus", "or", "compared"}:
                alt = "iui" if _is_ivf(seed) else "alternatives"
                found = [f"{seed} {modifier} {alt}", f"{seed} {modifier} surrogacy" if _is_ivf(seed) else f"{seed} {modifier} diy"]
        out.append(list(dict.fromkeys(found)))
    return out


async def _keyword_run(self: KeywordEngine, request: KeywordRequest) -> dict[str, Any]:
    seed = normalize(request.keyword)
    if not seed:
        raise ValueError("keyword must not be empty")
    unknown = set(request.groups) - set(kw_mod.GROUPS)
    if unknown:
        raise ValueError(f"unknown group(s): {', '.join(sorted(unknown))}")
    jobs = self._build_jobs(seed, request)
    suggestions = _suggestions(seed, jobs, request)
    ideas, groups_out = self._collect_ideas(seed, jobs, suggestions)
    local = [i for i in ideas if i.group == "local"]
    ideas = [i for i in ideas if i.group != "local"][:120 - len(local)] + local
    keep = {i.keyword for i in ideas}
    groups_out = {g: [m for m in ({**m, "keywords": [k for k in m["keywords"] if k in keep]} for m in mods) if m["keywords"]]
                  for g, mods in groups_out.items()}
    groups_out = {g: m for g, m in groups_out.items() if m}
    own = frozenset(t.lower() for t in self.settings.own_brand_terms)
    rivals = (kw_mod.COMPETITOR_BRANDS | {t.lower() for t in self.settings.competitor_terms}) - own
    for idea in ideas:
        idea.brand = brand_of(idea.keyword, own, frozenset(rivals))
    rng = _rng("serp", seed)
    paa = [{"question": q, "snippet": f"A short, plain-language explanation of {q.lower().rstrip('?')} (sample text).",
            "link": f"https://example.com/{re.sub(r'[^a-z0-9]+', '-', q.lower()).strip('-')}"}
           for q in [f"What is {seed}?", f"How much does {seed} cost?", f"Is {seed} safe?",
                     f"How long does {seed} take?"]] if request.include_serp else []
    related = [f"{seed} {t}" for t in rng.sample(_IVF_TAILS if _is_ivf(seed) else _GEN_TAILS, 6)] \
        if request.include_serp else []
    sent = len(jobs)
    return {
        "keyword": seed, "source": request.source, "country": request.country, "language": request.language,
        "region": request.region, "generated_at": utc_now_iso(), "duration_seconds": round(0.4 + rng.random(), 2),
        "total_keywords": len(ideas), "requests": {"sent": sent, "failed": 0, "serp_fallbacks": 0},
        "warnings": [WARNING],
        "counts": {g: sum(len(m["keywords"]) for m in groups_out.get(g, []))
                   for g in (*request.groups, *(("local",) if request.region else ()))},
        "intents": dict(kw_mod.Counter(i.intent for i in ideas)),
        "groups": groups_out, "clusters": cluster_keywords(ideas, seed),
        "people_also_ask": paa, "related_searches": related, "keywords": [i.to_dict() for i in ideas],
    }


# ------------------------------------------------------------------------------- social listening

_IVF_POSTS = [
    ("Has anyone done {q}? Looking for honest experiences", "We are 34 and 32, trying for 3 years. Doctor suggested {q}. Nervous about the process."),
    ("What is the real cost of {q} in India?", "Quotes range so much between clinics. How do people plan the budget?"),
    ("How many cycles does {q} usually take?", "First cycle did not work. Is it normal to need more than one attempt?"),
    ("Is {q} painful? Scared of injections", "Husband travels a lot, I will have to do the shots alone. Any tips?"),
    ("Confused between IUI and {q}, how to decide?", "AMH is 1.2 and tubes are fine. Doctor says either is possible."),
    ("Why is nobody talking about the stress of {q}?", "The waiting is terrible. Anxious and exhausted, feel alone in this."),
    ("Can diet and lifestyle improve {q} outcomes?", "Working night shifts. Does sleep matter? Frustrated with conflicting advice."),
    ("Which doctor should I consult for {q}?", "Found many clinics online, reviews look mixed. Worried about hidden charges."),
]
_GEN_POSTS = [
    ("Is {q} worth it? Honest opinions", "Considering {q} but there is so much conflicting info."),
    ("How do I get started with {q}?", "Complete beginner here. Where do I even begin?"),
    ("What is the real cost of {q}?", "Prices vary wildly. Anyone who has done this recently?"),
    ("Why does {q} keep failing for me?", "Third attempt, still frustrated. Any tips that actually helped?"),
    ("Best alternatives to {q}?", "Looking for cheaper options with similar results."),
    ("Which {q} should I pick for 2026?", "Narrowed it down to three. Hard to decide."),
]
_COMMENTS_IVF = ["Same here, the waiting is the hardest part. Stay strong.", "Our first cycle failed too, second worked. Do not lose hope.",
                 "What was the total cost for you? Quotes are all over the place.", "Does the clinic give a written estimate upfront?",
                 "Can you take leave during the stimulation phase?", "Great explanation, thank you. Very helpful and clear.",
                 "Terrible experience with counselling at one clinic, they were pushy.", "How long should we wait before trying again?"]
_COMMENTS_GEN = ["Thanks, this is really helpful.", "Same problem here, so frustrating.", "What is the price range for this?",
                 "How long did it take you to see results?", "Great breakdown, appreciate it.", "Is there a cheaper way to do it?"]
_SUBS = ["IndianFertility", "TTC_India", "InfertilityBabies", "AskIndia"]
_CHANNELS = ["Fertility Simplified", "Dr. Care Talks", "Parenthood Journey", "Health Explained India"]


def _ts(rng: random.Random, days: int = 240) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=rng.randint(1, days), hours=rng.randint(0, 23))
            ).replace(microsecond=0).isoformat()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def _build_records(request: SearchRequest, platforms: list[str]) -> list[Record]:
    q = request.query.strip()
    ql = q.lower()
    ivf = _is_ivf(q)
    posts = _IVF_POSTS if ivf else _GEN_POSTS
    comments = _COMMENTS_IVF if ivf else _COMMENTS_GEN
    rng = _rng("social", ql, request.geo_location)
    n = max(3, min(request.limit, 8))
    cn = max(2, min(request.comments_per_item, 4))
    recs: list[Record] = []

    def titles(k: int) -> list[tuple[str, str]]:
        picked = rng.sample(posts, min(k, len(posts)))
        return [(t.format(q=ql), b.format(q=ql)) for t, b in picked]

    def add(**kw: Any) -> None:
        recs.append(Record(timestamp=utc_now_iso(), published_at=kw.pop("published_at", None) or _ts(rng), **kw))

    if "google" in platforms:
        for i, (t, b) in enumerate(titles(n), 1):
            site = rng.choice(["healthline.example", "guidehub.example", "clinicnotes.example", "wellness.example"])
            add(platform="google", source_url=f"https://{site}/{_slug(t)}", title=t.rstrip("?") if i % 2 else t,
                content_snippet=b, engagement_score=round(10 - i * 0.6, 3), record_type="organic_result",
                metrics={"rank": i})
        for i, (t, b) in enumerate(titles(4), 1):
            add(platform="google", source_url=f"https://{rng.choice(['guide', 'faq'])}.example/{_slug(t)}", title=t,
                content_snippet=f"Short answer: it depends on individual factors; speak with a qualified specialist. ({ql})",
                engagement_score=round(9 - i * 0.5, 3), record_type="people_also_ask", metrics={"rank": i})
        for i, t in enumerate(rng.sample(_IVF_TAILS if ivf else _GEN_TAILS, 4), 1):
            add(platform="google", source_url=f"https://www.google.com/search?q={_slug(ql)}-{_slug(t)}",
                title=f"{ql} {t}", content_snippet="", engagement_score=round(6 - i * 0.4, 3),
                record_type="related_search", metrics={"rank": i})
    if "reddit" in platforms:
        for t, b in titles(n):
            sub, score, nc = rng.choice(_SUBS), rng.randint(15, 600), rng.randint(2, 60)
            url = f"https://www.reddit.com/r/{sub}/comments/{_seed(t, ql) % 10**6:x}/{_slug(t)}/"
            add(platform="reddit", source_url=url, title=t, content_snippet=b, author=f"u/{rng.choice(['asha', 'rk_90', 'nm_22', 'priya.s'])}",
                engagement_score=round(2 + score ** 0.5 * 0.55 + nc ** 0.5 * 0.3, 3), record_type="post",
                metrics={"score": score, "num_comments": nc, "upvote_ratio": round(rng.uniform(0.8, 0.98), 2), "subreddit": sub})
            for c in rng.sample(comments, cn):
                add(platform="reddit", source_url=url, title=f"r/{sub}: {t}", content_snippet=c,
                    author=f"u/{rng.choice(['meera', 'kunal_', 'dr_anon', 'sunita7'])}", record_type="comment",
                    engagement_score=round(1 + rng.random() * 4, 3),
                    metrics={"score": rng.randint(1, 80), "subreddit": sub, "question_url": url})
    if "quora" in platforms:
        for i, (t, b) in enumerate(titles(n), 1):
            url = f"https://www.quora.com/{_slug(t).title()}"
            add(platform="quora", source_url=url, title=t if t.endswith("?") else t + "?", content_snippet=b,
                engagement_score=round(9 - i * 0.5, 3), record_type="question",
                metrics={"rank": i, "question_answer_count": rng.randint(0, 6)})
            for c in rng.sample(comments, min(2, cn)):
                add(platform="quora", source_url=url + f"/answer/{rng.randint(1000, 9999)}", title=t, content_snippet=c,
                    author=rng.choice(["Anita Verma", "Rahul Menon", "Dr. S. Rao"]), record_type="answer",
                    engagement_score=round(1 + rng.random() * 5, 3),
                    metrics={"upvotes": rng.randint(2, 400), "question_url": url})
    if "youtube" in platforms:
        for i, (t, b) in enumerate(titles(n), 1):
            ch, views = rng.choice(_CHANNELS), rng.randint(2_000, 900_000)
            vid = f"dQ{_seed(t) % 10**9:09d}"[:11]
            url = f"https://www.youtube.com/watch?v={vid}"
            add(platform="youtube", source_url=url, title=t, content_snippet=b, author=ch, record_type="video",
                engagement_score=round(8 + views ** 0.25 * 0.4, 3),
                metrics={"views": views, "likes": views // 28, "comments": views // 400, "channel": ch})
            for c in rng.sample(comments, min(2, cn)):
                add(platform="youtube", source_url=url, title=f"{ch}: {t}", content_snippet=c, author=f"@{rng.choice(['sneha', 'amit', 'rina', 'vik'])}{rng.randint(1, 99)}",
                    record_type="comment", engagement_score=round(1 + rng.random() * 3, 3),
                    metrics={"likes": rng.randint(0, 120), "question_url": url})
    for plat, rtype in (("instagram", "hashtag_post"), ("facebook", "page_post")):
        if plat not in platforms:
            continue
        for t, b in titles(max(3, n - 2)):
            gid = str(17_800_000_000_000_000 + _seed(plat, t) % 10**12)
            url = f"https://www.{plat}.com/p/{_slug(t)[:20]}-{gid[-6:]}/"
            likes, nc = rng.randint(40, 5000), rng.randint(3, 120)
            add(platform=plat, source_url=url, title=t, content_snippet=b, author=rng.choice(["fertility.diaries", "momtobe.india", "clinic.official"]),
                engagement_score=round(4 + likes ** 0.3 + nc ** 0.4, 3), record_type=rtype,
                metrics={"likes": likes, "comments": nc, "graph_id": gid})
            for c in rng.sample(comments, cn):
                add(platform=plat, source_url=url, title=f"{plat}: {t}", content_snippet=c,
                    author=rng.choice(["sunita_k", "r.joshi", "pooja.m", "nidhi_t"]), record_type="comment",
                    engagement_score=round(1 + rng.random() * 3, 3),
                    metrics={"likes": rng.randint(0, 40), "graph_id": gid})
    return recs


async def _aggregator_run(self: Aggregator, request: SearchRequest, platforms: Any = tuple(SOURCE_REGISTRY)) -> dict[str, Any]:
    platforms = list(platforms)
    unknown = set(platforms) - set(SOURCE_REGISTRY)
    if unknown:
        raise ValueError(f"Unknown platform(s): {', '.join(sorted(unknown))}")
    records = self._dedupe(_build_records(request, platforms))
    analysis.SentimentScorer().apply(records)
    order = {name: i for i, name in enumerate(SOURCE_REGISTRY)}
    records.sort(key=lambda r: (order.get(r.platform, 99), -r.engagement_score))
    rng = _rng("status", request.query)
    status = {}
    for p in platforms:
        n = sum(1 for r in records if r.platform == p)
        status[p] = {"status": "ok", "count": n, "elapsed_seconds": round(0.3 + rng.random() * 2, 2),
                     "warnings": [WARNING]} if n else {"status": "ok", "count": 0, "elapsed_seconds": 0.1}
    return {
        "query": request.query, "generated_at": utc_now_iso(), "duration_seconds": round(2 + rng.random() * 3, 2),
        "total_results": len(records), "platforms": status,
        "insights": {
            "trending_topics": analysis.trending_topics(records, request.query),
            "audience_questions": analysis.audience_questions(records),
            "open_queries": analysis.open_queries(records),
            "platform_breakdown": analysis.platform_breakdown(records),
            "pain_points": analysis.pain_points(records),
            "sentiment": analysis.sentiment_summary(records),
        },
        "results": [r.to_dict() for r in records],
    }


def _availability(self: Aggregator) -> dict[str, tuple[bool, str]]:
    return {name: (True, "") for name in SOURCE_REGISTRY}


# ------------------------------------------------------------------------- AI questions / answers

_AIQ = [("What is {s} and how does it work?", "exploring", "TOFU", "People start by asking for a plain explanation"),
        ("I'm 35 and my doctor suggested {s}. Should I be worried?", "exploring", "TOFU", "First reaction after a doctor's suggestion"),
        ("How much does {s} cost in {r}?", "comparing", "Local", "Budgeting before choosing a clinic"),
        ("Which is the best clinic for {s} in {r}?", "deciding", "Local", "Choosing where to go"),
        ("What is the success rate of {s} at different ages?", "comparing", "MOFU", "Wants realistic expectations"),
        ("Is {s} painful? What happens on the day?", "exploring", "TOFU", "Fear of the procedure"),
        ("{s} vs IUI, which one should I choose?", "comparing", "MOFU", "Comparing options"),
        ("What should I eat during {s}?", "in treatment", "TOFU", "Looking for practical daily guidance"),
        ("Can I work normally during {s}?", "in treatment", "TOFU", "Planning leave and routine"),
        ("How many cycles of {s} are usually needed?", "comparing", "MOFU", "Planning time and money"),
        ("Does insurance cover {s} in India?", "deciding", "BOFU", "Financial planning"),
        ("Mera AMH low hai, kya {s} possible hai?", "exploring", "TOFU", "Hinglish phrasing of a common worry"),
        ("What are the risks and side effects of {s}?", "exploring", "TOFU", "Safety concerns"),
        ("How do I choose a doctor for {s} near {r}?", "deciding", "Local", "Local clinic search"),
        ("What are the common myths about {s}?", "exploring", "TOFU", "Checking what is true"),
        ("What tests are needed before starting {s}?", "exploring", "TOFU", "Preparation"),
        ("Is {s} safe for the baby born through it?", "exploring", "TOFU", "Safety for the child"),
        ("How long should I rest after {s}?", "after treatment", "TOFU", "Recovery"),
        ("What to do if the first cycle of {s} fails?", "after treatment", "MOFU", "Coping with an unsuccessful attempt"),
        ("Are there EMI or package options for {s}?", "deciding", "BOFU", "Payment options"),
        ("How early can I take a pregnancy test after {s}?", "after treatment", "TOFU", "The waiting period"),
        ("Can lifestyle changes improve the chances with {s}?", "in treatment", "TOFU", "Looking for control"),
        ("What is the right age to consider {s}?", "exploring", "TOFU", "Timing"),
        ("Can stress affect {s} results?", "in treatment", "TOFU", "Stress during treatment"),
        ("What questions should I ask the doctor before {s}?", "deciding", "MOFU", "Preparing for a consultation")]


async def _ai_questions(settings: Any, keyword: str, country: str = "in", region: str | None = None,
                        client: Any = None) -> dict[str, Any]:
    from .regional import nmc_flags
    s, r = keyword.strip().lower(), (region or "India")
    rng = _rng("aiq", s, country, region)
    picked = rng.sample(_AIQ, len(_AIQ))
    questions = []
    for text, stage, label, why in picked:
        q = text.format(s=s, r=r)
        questions.append({"question": q, "stage": stage, "label": label, "why_people_ask": why, "estimated": True,
                          "nmc_note": "; ".join(f["issue"] for f in nmc_flags(q)) or None})
    return {"keyword": keyword, "country": country, "region": region, "questions": questions,
            "note": "Estimated by AI from typical phrasing; not measured from real assistant traffic. "
                    "(Dummy data - not generated by a model.)", "model": "dummy"}


def _answer_text(question: str) -> str:
    topic = question.rstrip("?").strip()
    return (f"There is no single answer, because it depends on age, medical history and test results. In general, "
            f"{topic[:1].lower() + topic[1:]} is something a specialist can answer properly after a short consultation "
            f"and a few basic tests. Start by writing down your questions and bringing earlier reports along. "
            f"Ask the doctor to explain each step, the likely timeline and the full estimate in writing, so there are "
            f"no surprises later. Small routine changes such as regular sleep, balanced meals and managing stress can "
            f"help you feel better through the process, but they are not a substitute for medical advice. "
            f"Please speak with a qualified fertility specialist about your own situation.")


async def _answers_for(settings: Any, cache: Any, items: list[dict[str, Any]], *, generate: bool,
                       refresh: bool = False, client: Any = None) -> dict[str, dict[str, Any] | None]:
    from .regional import nmc_flags
    keyed = {answer_key(i["source_url"], i["question"]): i for i in items[:MAX_BATCH]}
    result = {k: (None if refresh else cache.get(k)) for k in keyed}
    missing = [k for k, v in result.items() if v is None]
    if generate and missing:
        now = utc_now_iso()
        written = {}
        for k in missing:
            text = _answer_text(keyed[k]["question"])
            written[k] = {"answer": text, "language": "English", "nmc_flags": nmc_flags(text), "model": "dummy", "created_at": now}
        cache.put_many(written, {k: keyed[k]["question"] for k in written})
        result.update(written)
    return result


# ----------------------------------------------------------------------------------------- install

def install() -> None:
    """Patch the live classes/functions, and the names `server` already imported, with dummy versions."""
    KeywordEngine.run = _keyword_run  # type: ignore[method-assign]
    Aggregator.run = _aggregator_run  # type: ignore[method-assign]
    Aggregator.availability = _availability  # type: ignore[method-assign]
    import seo_connect.aiquestions as aiq
    import seo_connect.answer_writer as aw
    aiq.ai_assistant_questions = _ai_questions
    aw.answers_for = _answers_for
    server = sys.modules.get("server")
    if server is not None:
        for name, fn in (("ai_assistant_questions", _ai_questions), ("answers_for", _answers_for)):
            if hasattr(server, name):
                setattr(server, name, fn)
