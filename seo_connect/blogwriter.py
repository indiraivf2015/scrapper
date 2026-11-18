"""Full blog articles for blog slots of a campaign plan, written to read like a person wrote them.

Each article follows its slot's brief (objective, questions, outline, must-include / avoid, allowed CTA), the
NMC rules shared with the rest of the app, the current project's field (IVF for Indira and Abha), and is
built for answer engines: question headings with a short direct answer first, plus an FAQ block.

"Human" here means the draft is checked for the phrases and patterns that make text read as machine-written
(delve, tapestry, "in today's fast-paced world", not-X-but-Y, em-dash chains...). If the draft has them, it is
sent back once with the exact list to rewrite. The result still needs a medical and compliance review: it is a
draft for the team, not something to publish unread.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import anthropic

from .config import Settings
from .blogplans import FUNNEL_GUIDE
from .scriptgen import FALLBACK_BETA, SYSTEM_PROMPT, ScriptGenError, for_institution, post_check

CACHE_TABLE = None  # seo_connect.db.Table("cache"), set by the server when PostgreSQL is configured
CACHE_SECONDS = 30 * 24 * 3600

LENGTH = {"Blog post": "1,200-1,600 words", "FAQ page": "800-1,200 words", "Guide": "1,800-2,200 words"}

BLOG_TASK = """

TASK NOW: write the complete, publish-ready article for ONE blog slot of the plan (you are writing final copy
now, not a brief). Follow the slot's brief: its objective, key messages, questions to answer, outline,
must-include and avoid lists, and the only CTA allowed. The NMC rules above apply in full.

Write like a careful, warm health writer on the institution's editorial team explaining things to one reader.
Sound like a person, not a machine:
- Open with the reader's real situation or question in one or two plain sentences. Never open with a
  definition, a statistic, or a sweeping line about the world or "today".
- Vary rhythm: mix short sentences with longer ones; an occasional one-line paragraph is fine. Paragraphs of
  2-4 sentences. Use contractions (you're, it's, don't) and "you".
- Be concrete: name the actual test, step, week, what the reader will see or be asked, what to bring, what
  to ask the doctor. Prefer one specific detail over three general ones.
- Make it local where it fits naturally: the city or state, its season, festivals, language and how families
  there decide (from the regional hook). No stereotypes.
- Indian English spelling (centre, colour, programme). Never state a price or invent one.
- Reader-facing text never contains [PLACEHOLDER] or any square-bracket note. Use clinic_facts exactly for addresses, phone numbers, hours, services and doctors. If a detail is not in clinic_facts, write around it the way a person would ("ask the team which languages your counsellor speaks when you book", "your itemised estimate will list this"). Never state a price. The only brackets allowed: "Reg. No. [SMC/NMR NO.]" right after a named doctor, and the final review line.
- Do NOT use these words or phrases anywhere: delve, dive in / deep dive, navigate (as in a journey), embark,
  journey (more than once), realm, tapestry, testament, landscape, crucial, pivotal, paramount, vital role,
  plays a key role, seamless, robust, holistic, comprehensive guide, unlock, empower, elevate, leverage, foster,
  game-changer, cutting-edge, state-of-the-art, "in today's world", "in today's fast-paced world",
  "in this article", "let's explore", "it's important to note", "it is worth noting", "rest assured",
  "look no further", "whether you're ... or ...", "in conclusion", "in summary", "ultimately".
- Do not start sentences with Moreover, Furthermore, Additionally or Notably.
- No "it's not X, it's Y" / "not just X but Y" constructions, no lists of three adjectives, no rhetorical
  question runs. At most two em dashes in the whole article (use commas or full stops). No exclamation marks,
  no emoji, no bold except at most three key terms.
- Headings in sentence case. Never claim personal experience ("I've seen", "as a mother"), and no patient
  stories, testimonials or quotes from patients (NMC).

Structure (Markdown in body_markdown; the H1 goes in `h1`, not in the body):
- A short introduction (2-3 short paragraphs).
- ## sections written as the questions people actually search. Under each, FIRST a 40-60-word paragraph that
  answers the question directly and completely, THEN the detail (steps as a numbered list where there are
  steps).
- ## When to see a <<SPECIALIST>> : specific signs or timelines, calm and practical.
- ## Frequently asked questions : 4-6 ### questions, each answered in 40-80 words. Put the same questions and
  answers in `faq`.
- A short, kind closing paragraph that ends with the allowed CTA only (no "in conclusion").
  If a funnel_stage is given, write for that reader: TOFU educates; MOFU helps them compare and decide with facts
  (no success rates, rankings, reviews or testimonials); BOFU makes the next step easy and may close with a factual
  Class B booking line with the real centre, phone number or booking page from clinic_facts (no placeholders).
- Last line, on its own: "_AI-assisted content. Medically reviewed by Dr [NAME], [QUALIFICATIONS], Reg. No.
  [SMC/NMR NO.]._"
Length: {length}. Write in the slot's language (native script for Indian languages; keep code-mixing as the
slot describes). meta_title under 60 characters, meta_description under 155, slug lowercase-with-hyphens.
In `placeholders` list only the brackets you were allowed to keep (doctor registration numbers), else leave it empty. Compliance verdict AMBER whenever anything needs a human
to fill in or verify, otherwise GREEN.
"""

REVISE = """Rewrite this article so it reads like a person wrote it. These machine-sounding phrases or patterns
were found and must all go (rewrite the sentences around them, don't just swap synonyms):
{tells}
Keep the structure, facts, headings, FAQ, length, language, placeholders and every NMC rule. Return the full
article in the same JSON shape.

ARTICLE:
{article}"""

_S = {"type": "string"}
BLOG_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "required": ["meta_title", "meta_description", "slug", "h1", "body_markdown", "faq", "image", "placeholders",
                 "internal_links", "compliance"],
    "properties": {
        "meta_title": _S, "meta_description": _S, "slug": _S, "h1": _S, "body_markdown": _S,
        "faq": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                           "required": ["question", "answer"],
                                           "properties": {"question": _S, "answer": _S}}},
        "image": {"type": "object", "additionalProperties": False, "required": ["direction", "alt_text"],
                  "properties": {"direction": _S, "alt_text": _S}},
        "placeholders": {"type": "array", "items": _S},
        "internal_links": {"type": "array", "items": _S},
        "compliance": {"type": "object", "additionalProperties": False, "required": ["verdict", "notes"],
                       "properties": {"verdict": {"type": "string", "enum": ["GREEN", "AMBER"]}, "notes": _S}},
    },
}

# Phrases and patterns that make copy read as machine-written (checked after drafting).
_TELL_WORDS = [
    r"\bdelv(?:e|es|ing)\b", r"\bdeep dive\b", r"\bdive (?:in|into)\b", r"\bembark", r"\brealm\b", r"\btapestry\b",
    r"\btestament\b", r"\blandscape\b", r"\bcrucial\b", r"\bpivotal\b", r"\bparamount\b", r"\bvital role\b",
    r"\bplays? a key role\b", r"\bseamless(?:ly)?\b", r"\brobust\b", r"\bholistic\b", r"\bcomprehensive guide\b",
    r"\bunlock", r"\bempower", r"\belevate", r"\bleverag", r"\bfoster", r"\bgame[- ]changer\b", r"\bcutting[- ]edge\b",
    r"\bstate[- ]of[- ]the[- ]art\b", r"\bin today's (?:fast-paced )?world\b", r"\bin this article\b", r"\blet's explore\b",
    r"\bit(?:'s| is) important to note\b", r"\bit is worth noting\b", r"\brest assured\b", r"\blook no further\b",
    r"\bin conclusion\b", r"\bin summary\b", r"\bnavigat(?:e|ing) (?:the|this|your) (?:journey|path|process)\b",
]
_TELL_PATTERNS = [
    (re.compile(r"(?m)(?:^|[.!?]\s+)(Moreover|Furthermore|Additionally|Notably),"), "sentence opener “{0}”"),
    (re.compile(r"\bnot (?:just|only|merely) [^.,;]{1,40},? but\b", re.I), "“not just … but …” construction"),
    (re.compile(r"\bit(?:'s| is) not (?:just |only |about )?[^.,;]{1,40}[,;] it(?:'s| is)\b", re.I), "“it's not X, it's Y” construction"),
]


_ALLOWED_BRACKETS = re.compile(r"\[(SMC/NMR NO\.|NAME|QUALIFICATIONS)\]")


def style_tells(text: str) -> list[str]:
    """Machine-sounding phrases and leftover placeholders in the copy (empty = reads as written by a person)."""
    found: list[str] = []
    leftovers = [m.group(0) for m in re.finditer(r"\[[^\]\n]{2,80}\]", text) if not _ALLOWED_BRACKETS.fullmatch(m.group(0))]
    if leftovers:
        found.append(f"placeholder text left for the reader ({leftovers[0]}): use the clinic facts or write around it")
    lower = text.lower()
    for pattern in _TELL_WORDS:
        m = re.search(pattern, lower)
        if m:
            found.append(f"“{m.group(0)}”")
    for regex, label in _TELL_PATTERNS:
        m = regex.search(text)
        if m:
            found.append(label.format(m.group(1) if m.groups() else ""))
    dashes = text.count("—")
    if dashes > 2:
        found.append(f"{dashes} em dashes (keep to two at most)")
    if text.count("!") > 0:
        found.append("exclamation marks")
    return found


def words(text: str) -> int:
    return len(re.sub(r"[#*_>`\[\]()-]", " ", text).split())


def _cache_key(settings: Settings, slot: dict[str, Any], context: dict[str, Any]) -> str:
    raw = json.dumps([getattr(settings, "brand_name", ""), getattr(settings, "specialty", ""), slot, context],
                     sort_keys=True, ensure_ascii=False, default=str)
    return "blog:" + hashlib.sha256(raw.encode()).hexdigest()[:24]


async def _call(client: anthropic.AsyncAnthropic, settings: Settings, system: str, user: str) -> dict[str, Any]:
    try:
        async with client.beta.messages.stream(
                model=settings.content_model, max_tokens=24000, betas=[FALLBACK_BETA], fallbacks="default",
                system=system,
                output_config={"effort": settings.content_effort, "format": {"type": "json_schema", "schema": BLOG_SCHEMA}},
                messages=[{"role": "user", "content": user}]) as stream:
            response = await stream.get_final_message()
    except anthropic.AuthenticationError as exc:
        raise ScriptGenError("ANTHROPIC_API_KEY was rejected. Check the key in .env.") from exc
    except anthropic.RateLimitError as exc:
        raise ScriptGenError("Claude API rate limit reached. Try again in a minute.") from exc
    except anthropic.BadRequestError as exc:
        raise ScriptGenError(f"Claude API rejected the request: {exc.message}") from exc
    except anthropic.APIStatusError as exc:
        raise ScriptGenError(f"Claude API error {exc.status_code}. Try again shortly.") from exc
    except anthropic.APIConnectionError as exc:
        raise ScriptGenError("Could not reach the Claude API (network).") from exc
    if response.stop_reason == "refusal":
        raise ScriptGenError("The model declined to write this article. Change the slot's topic and try again.")
    if response.stop_reason == "max_tokens":
        raise ScriptGenError("The article was cut off (too long). Try again.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ScriptGenError("The article came back in an unexpected format. Try again.") from exc


async def write_blog(settings: Settings, slot: dict[str, Any], context: dict[str, Any], *, refresh: bool = False,
                     client: anthropic.AsyncAnthropic | None = None, clinic_facts: str = "") -> dict[str, Any]:
    """One full article for a blog slot. `context`: month, territory, tone, language plan from the plan."""
    key = _cache_key(settings, slot, {**context, "facts": clinic_facts})
    use_cache = CACHE_TABLE is not None and client is None
    if use_cache and not refresh:
        cached = CACHE_TABLE.get_fresh(key, CACHE_SECONDS)
        if cached:
            return {**cached, "cached": True}
    if client is None:
        if not settings.anthropic_api_key:
            raise ScriptGenError("Set ANTHROPIC_API_KEY in .env to write blog articles.")
        client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

    fmt = slot.get("format") or "Blog post"
    system = for_institution(SYSTEM_PROMPT + BLOG_TASK.replace("{length}", LENGTH.get(fmt, LENGTH["Blog post"])), settings)
    request = {"institution_name": settings.brand_name or "[INSTITUTION NAME]", "field": getattr(settings, "specialty", ""),
               "plan_context": context, "slot": slot,
               "clinic_facts": clinic_facts or "none on file: name the institution only, give no address, phone or doctor"}
    if slot.get("funnel") in FUNNEL_GUIDE:  # blog planner topics: write for the reader's stage in the funnel
        request["funnel_stage"] = f"{slot['funnel']}: {FUNNEL_GUIDE[slot['funnel']]}"
    article = await _call(client, settings, system,
                          "Write this article and return the JSON object.\n\n" + json.dumps(request, ensure_ascii=False, indent=2))
    tells = style_tells(article["body_markdown"] + " " + article["h1"] + " " + " ".join(f["answer"] for f in article["faq"]))
    revised = False
    if tells:  # one rewrite with the exact list; whatever remains is shown to the editor
        article = await _call(client, settings, system, REVISE.format(
            tells="\n".join(f"- {t}" for t in tells), article=json.dumps(article, ensure_ascii=False)))
        revised = True
        tells = style_tells(article["body_markdown"] + " " + article["h1"] + " " + " ".join(f["answer"] for f in article["faq"]))
    result = {**article, "word_count": words(article["body_markdown"]), "style_check": tells, "revised": revised,
              "nmc_check": post_check({"h1": article["h1"], "body": article["body_markdown"], "faq": article["faq"]}),
              "format": fmt, "date": slot.get("date"), "cached": False}
    if use_cache:
        CACHE_TABLE.put(key, result)
    return result
