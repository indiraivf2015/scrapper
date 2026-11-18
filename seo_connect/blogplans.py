"""Blog planner: a month of blog topics across the IVF patient funnel (TOFU / MOFU / BOFU), saved per project.

Topics come from real search demand (Google autocomplete for the project's own keywords, local to the chosen
place), are planned by Claude within the NMC rules, and are de-duplicated against every topic already planned
for the project, so a saved plan never repeats an earlier one. Articles are written later, one topic at a time
(seo_connect.blogwriter), and saved inside the plan.
"""

from __future__ import annotations

import calendar
import json
import re
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import anthropic

from .config import Settings
from .scriptgen import FALLBACK_BETA, SYSTEM_PROMPT, ScriptGenError, for_institution

FUNNELS = ("TOFU", "MOFU", "BOFU")
DEFAULT_MIX = {"TOFU": 15, "MOFU": 35, "BOFU": 50}  # most weight on consideration and conversion

FUNNEL_GUIDE = {
    "TOFU": "Top of funnel (awareness): the reader is exploring a fertility problem. Explain symptoms, causes, tests and "
            "when to get checked, in plain words. Class A education; no promotion of the institution.",
    "MOFU": "Middle of funnel (consideration): the reader is comparing options and centres. Help them choose well with "
            "facts: how to compare IVF centres (lab standards, embryologist team, counselling, transparent itemised "
            "estimates, registration under the ART Act), what each cost line covers, treatment options compared, which "
            "tests to do first, what to ask at a consultation. NEVER success rates, comparisons with named centres, "
            "testimonials, reviews or patient stories (NMC). Class A, or Class B for the institution's own facts.",
    "BOFU": "Bottom of funnel (conversion): the reader is ready to consult. Remove friction: what happens at the first "
            "consultation, documents and reports to bring, how counselling works, how the itemised estimate is shared, "
            "how follow-ups and the treatment calendar work, how to book. Class B factual institutional information: "
            "the institution's name, address, timings and booking contact as [PLACEHOLDER] are allowed as the CTA. No "
            "offers, discounts, urgency or doctor promotion.",
}

PLANNER_TASK = """

TASK NOW: plan blog topics for one month for the institution's website, across the patient funnel. You get the
research the team ran: real searches (Google autocomplete and the team's Keyword research, with an intent/funnel
guess), Google Trends (which searches are rising or falling in the place), Social listening (the open questions,
pain points and topics people actually discuss on Google, YouTube, Instagram, Facebook, Reddit and Quora), the place,
the number of topics wanted per funnel stage, and every topic ALREADY planned for this institution. Rules:
- Market research (web research on the place: events this month, language and tone, culture, season, health
  context, local search terms, sensitivities) tells you what is relevant locally right now: tie topics to it where
  it fits naturally (a festival week, the wedding season, local worries), never forced.
- Use all of it: searches give the target keywords; Trends tells you what is rising now (favour it, and time it
  in the month); Social listening gives the real worries and questions, which make the strongest MOFU and BOFU
  topics (fears about cost, choosing a centre, first visit, procedures). Record what each topic was built from
  in built_from (keyword / trend / social, "" when not used).
- Every topic must be squarely about the institution's field (<<SPECIALTY>>) and useful to someone in that stage.
- Base topics on the real searches given; pick the clearest search as target_keyword (rewrite broken autocomplete
  grammar into a natural phrase, never include site or file words like reddit, quora, pdf).
- No duplication: never repeat or lightly reword a topic from the existing list or from your own list. Each topic
  must answer a different question.
- Funnel stages:
  TOFU: {tofu}
  MOFU: {mofu}
  BOFU: {bofu}
- Make topics local where the searches are local (the place given), never another country or city.
- local_title: when a local language is requested, the same headline written natively in that language and
  script (not a word-for-word translation, natural to a reader there); "" when only English is requested.
- title: a natural, specific blog headline in sentence case (not clickbait, no superlatives, no numbers you can't
  back up). angle: one sentence on what makes this piece useful. outline: 4-7 H2 questions the article answers.
- Return MORE topics than asked (about 30% extra) so duplicates can be dropped; keep the same funnel balance.
"""

_S = {"type": "string"}
TOPICS_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["topics"],
    "properties": {"topics": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["funnel", "title", "local_title", "target_keyword", "secondary_keywords", "search_intent", "angle",
                     "outline", "cta", "nmc_class", "built_from"],
        "properties": {
            "funnel": {"type": "string", "enum": list(FUNNELS)}, "title": _S, "local_title": _S, "target_keyword": _S,
            "secondary_keywords": {"type": "array", "items": _S}, "search_intent": _S, "angle": _S,
            "outline": {"type": "array", "items": _S}, "cta": _S,
            "nmc_class": {"type": "string", "enum": ["A", "B"]},
            "built_from": {"type": "object", "additionalProperties": False, "required": ["keyword", "trend", "social"],
                           "properties": {"keyword": _S, "trend": _S, "social": _S}},
        }}}},
}

# Social listening for "ivf kolkata" also catches posts that merely mention a word (wedding drama, driving tests):
# research only keeps what is about the project's field.
_FERTILITY = re.compile(
    r"\b(ivf|iui|icsi|ttc|fertil\w*|infertil\w*|pregnan\w*|conceiv\w*|concept\w*|embryo\w*|sperm\w*|semen|egg|eggs|ovar\w*|"
    r"ovulat\w*|amh|pcos|pcod|endometrio\w*|fibroid\w*|uter\w*|tube|tubes|tubal|miscarri\w*|implant\w*|transfer|"
    r"test tube|surrogac\w*|hormone\w*|period|periods|menstru\w*|baby|babies|parenthood|motherhood|gynae\w*|obgyn|"
    r"বন্ধ্যা\w*|গর্ভ\w*|আইভিএফ|সন্তান\w*)", re.I)
_URL = re.compile(r"\(?https?://\S+\)?")


def on_topic(text: str, project: dict[str, Any] | None = None) -> bool:
    """True when the text is about the project's field (its keywords, specialty words or fertility care)."""
    text = text or ""
    if _FERTILITY.search(text):
        return True
    project = project or {}
    words = {w.lower() for w in project.get("sample_keywords") or [] if len(w) > 2}
    words |= {w.lower() for w in re.findall(r"[A-Za-z]{5,}", project.get("specialty") or "")}
    low = text.lower()
    return any(re.search(rf"\b{re.escape(w)}", low) for w in words)


def tidy(text: str, limit: int = 220) -> str:
    """Research text for people to read: no raw links, one line, cut at a word."""
    text = " ".join(_URL.sub("", text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


_STOP = frozenset("a an the of in on for to and or is are what how why when which who does do can should with at by "
                  "your you my me i it its be this that from vs versus near".split())
_WORD = re.compile(r"[a-z0-9]+")


def topic_words(text: str) -> set[str]:
    words = {w for w in _WORD.findall((text or "").lower()) if w not in _STOP and len(w) > 1}
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words}  # tests/test, costs/cost


def is_duplicate(a: str, b: str, threshold: float = 0.6) -> bool:
    """Same topic in other words: most of the meaningful words overlap."""
    wa, wb = topic_words(a), topic_words(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= threshold if min(len(wa), len(wb)) >= 3 else wa == wb


def quotas(count: int, mix: dict[str, int]) -> dict[str, int]:
    total = sum(max(0, mix.get(f, 0)) for f in FUNNELS) or 100
    raw = {f: count * max(0, mix.get(f, 0)) / total for f in FUNNELS}
    out = {f: int(raw[f]) for f in FUNNELS}
    for f in sorted(FUNNELS, key=lambda f: raw[f] - out[f], reverse=True)[:count - sum(out.values())]:
        out[f] += 1
    return out


def publish_dates(month: str, count: int) -> list[str]:
    """Evenly spread publishing days through the month (weekdays preferred)."""
    y, m = map(int, month.split("-"))
    days = [date(y, m, d) for d in range(1, calendar.monthrange(y, m)[1] + 1)]
    weekdays = [d for d in days if d.weekday() < 5] or days
    if count <= 0:
        return []
    if count > len(weekdays):  # more posts than weekdays (e.g. one a day for 30 days): use every day
        weekdays = days[:count] if count <= len(days) else days
    step = len(weekdays) / count
    return [weekdays[min(len(weekdays) - 1, int(i * step + step / 2))].isoformat() for i in range(count)]


def pick_topics(candidates: list[dict[str, Any]], existing: list[str], count: int,
                mix: dict[str, int]) -> list[dict[str, Any]]:
    """Fill each funnel's quota with topics that repeat nothing (saved plans or each other)."""
    want = quotas(count, mix)
    taken: list[str] = []
    chosen: dict[str, list[dict[str, Any]]] = {f: [] for f in FUNNELS}
    spare: list[dict[str, Any]] = []
    for t in candidates:
        label = f"{t['title']} {t['target_keyword']}"
        if any(is_duplicate(label, e) or is_duplicate(t["target_keyword"], e) for e in existing + taken):
            continue
        taken.append(label)
        (chosen[t["funnel"]] if len(chosen[t["funnel"]]) < want[t["funnel"]] else spare).append(t)
    for f in FUNNELS:  # a stage short of topics borrows unused ones only from the next stage down the funnel
        while len(chosen[f]) < want[f] and spare:
            nxt = next((s for s in spare if s["funnel"] == f), None) or next(
                (s for s in spare if FUNNELS.index(s["funnel"]) > FUNNELS.index(f)), None)
            if not nxt:
                break
            spare.remove(nxt)
            chosen[f].append(nxt)
    return [t for f in FUNNELS for t in chosen[f]]


async def plan_topics(settings: Settings, *, month: str, place: str, count: int, mix: dict[str, int],
                      searches: list[dict[str, Any]], existing: list[str], trends: list[dict[str, Any]] | None = None,
                      social: dict[str, Any] | None = None, market: dict[str, Any] | None = None,
                      languages: list[str] | None = None,
                      client: anthropic.AsyncAnthropic | None = None) -> list[dict[str, Any]]:
    if client is None:
        if not settings.anthropic_api_key:
            raise ScriptGenError("Set ANTHROPIC_API_KEY in .env to plan blog topics.")
        client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    want = quotas(count, mix)
    system = for_institution(SYSTEM_PROMPT + PLANNER_TASK.format(
        tofu=FUNNEL_GUIDE["TOFU"], mofu=FUNNEL_GUIDE["MOFU"], bofu=FUNNEL_GUIDE["BOFU"]), settings)
    request = {"institution_name": settings.brand_name or "[INSTITUTION NAME]", "field": getattr(settings, "specialty", ""),
               "month": month, "place": place or "India", "topics_wanted": want,
               "already_planned_do_not_repeat": existing[:400], "real_searches": searches[:250],
               "google_trends": trends or "not available", "social_listening": social or "not available",
               "market_research": market or "not available",
               "local_language_for_local_title": next((l for l in (languages or []) if l != "en"), None) or "none (leave \"\")"}
    try:
        async with client.beta.messages.stream(
                model=settings.content_model, max_tokens=32000, betas=[FALLBACK_BETA], fallbacks="default", system=system,
                output_config={"effort": settings.content_effort, "format": {"type": "json_schema", "schema": TOPICS_SCHEMA}},
                messages=[{"role": "user", "content": "Plan the topics and return the JSON object.\n\n"
                           + json.dumps(request, ensure_ascii=False, indent=2)}]) as stream:
            response = await stream.get_final_message()
    except anthropic.AuthenticationError as exc:
        raise ScriptGenError("ANTHROPIC_API_KEY was rejected. Check the key in .env.") from exc
    except anthropic.RateLimitError as exc:
        raise ScriptGenError("Claude API rate limit reached. Try again in a minute.") from exc
    except anthropic.APIStatusError as exc:
        raise ScriptGenError(f"Claude API error {exc.status_code}. Try again shortly.") from exc
    except anthropic.APIConnectionError as exc:
        raise ScriptGenError("Could not reach the Claude API (network).") from exc
    if response.stop_reason in ("refusal", "max_tokens"):
        raise ScriptGenError("The topic plan couldn't be completed. Try again with fewer topics.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text)["topics"]
    except (ValueError, KeyError) as exc:
        raise ScriptGenError("The topic plan came back in an unexpected format. Try again.") from exc


def interleave(topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Spread the stages through the month in proportion, so every week has awareness, consideration and conversion."""
    buckets = {f: [t for t in topics if t["funnel"] == f] for f in FUNNELS}
    total = {f: len(b) for f, b in buckets.items()}
    used = dict.fromkeys(FUNNELS, 0)
    out = []
    while len(out) < len(topics):
        f = min((f for f in FUNNELS if used[f] < total[f]), key=lambda f: ((used[f] + 0.5) / total[f], FUNNELS.index(f)))
        out.append(buckets[f][used[f]])
        used[f] += 1
    return out


def new_plan(*, project_id: str, month: str, place: str, mix: dict[str, int], topics: list[dict[str, Any]],
             by: str | None, searches_used: int, sources: dict[str, Any] | None = None,
             languages: list[str] | None = None, research: dict[str, Any] | None = None) -> dict[str, Any]:
    dates = publish_dates(month, len(topics))
    items = []
    for d, t in zip(dates, interleave(topics)):
        items.append({"id": uuid.uuid4().hex[:8], "date": d, "funnel": t["funnel"], "title": t["title"],
                      "local_title": t.get("local_title", ""),
                      "target_keyword": t["target_keyword"], "secondary_keywords": t.get("secondary_keywords", []),
                      "search_intent": t.get("search_intent", ""), "angle": t.get("angle", ""),
                      "outline": t.get("outline", []), "cta": t.get("cta", ""), "nmc_class": t.get("nmc_class", "A"),
                      "built_from": t.get("built_from") or {}, "status": "planned", "article": None})
    items.sort(key=lambda x: x["date"])
    return {"id": uuid.uuid4().hex[:12], "project_id": project_id, "month": month, "place": place or "India",
            "mix": mix, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "created_by": by,
            "searches_used": searches_used, "sources": sources or {}, "languages": languages or ["en"],
            "research": research or {}, "items": items}


def summary(plan: dict[str, Any]) -> dict[str, Any]:
    items = plan.get("items", [])
    return {"id": plan["id"], "project_id": plan.get("project_id"), "month": plan["month"], "place": plan.get("place"),
            "created_at": plan.get("created_at"), "created_by": plan.get("created_by"), "topics": len(items),
            "written": sum(1 for i in items if i.get("article")),
            "funnel": {f: sum(1 for i in items if i["funnel"] == f) for f in FUNNELS}}


class BlogPlanStore:
    """Saved plans per project: PostgreSQL table `blog_plans`, or JSON files under data/blog_plans."""

    def __init__(self, table: Any = None, folder: Path | None = None) -> None:
        self.table = table
        self.folder = None if table is not None else folder
        self._mem: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        if self.folder and self.folder.is_dir():
            for f in self.folder.glob("*.json"):
                try:
                    self._mem[f.stem] = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue

    def save(self, plan: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.table is not None:
                self.table.put(plan["id"], plan, summary(plan))
            else:
                self._mem[plan["id"]] = plan
                if self.folder:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    (self.folder / f"{plan['id']}.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        return plan

    def get(self, plan_id: str) -> dict[str, Any] | None:
        if not re.fullmatch(r"[0-9a-f]{12}", plan_id or ""):
            return None
        return self.table.get(plan_id) if self.table is not None else self._mem.get(plan_id)

    def list(self, project_id: str, default_project: str | None = None) -> list[dict[str, Any]]:
        mine = lambda pid: (pid or default_project) == project_id  # noqa: E731
        if self.table is not None:
            rows = [m for _, m in self.table.list_meta(1000) if m and mine(m.get("project_id"))]
        else:
            rows = [summary(p) for p in self._mem.values() if mine(p.get("project_id"))]
        return sorted(rows, key=lambda r: r.get("created_at") or "", reverse=True)

    def delete(self, plan_id: str) -> bool:
        with self._lock:
            if self.table is not None:
                return self.table.delete(plan_id)
            found = self._mem.pop(plan_id, None) is not None
            if found and self.folder:
                (self.folder / f"{plan_id}.json").unlink(missing_ok=True)
            return found

    def existing_topics(self, project_id: str, default_project: str | None = None) -> list[str]:
        """Every topic already planned for the project (titles + keywords), newest plans first."""
        out: list[str] = []
        for s in self.list(project_id, default_project):
            plan = self.get(s["id"]) or {}
            out += [f"{i['title']} {i['target_keyword']}" for i in plan.get("items", [])]
        return out
