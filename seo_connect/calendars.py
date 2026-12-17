"""Keyword calendars saved per project, and the content Claude writes into them over MCP.

A calendar is built without any Claude API call: keyword research (autocomplete) plus the rule-based planner,
with a TOFU / MOFU / BOFU mix. The hook, script, caption and CTA of each post are then written by Claude in the
user's own Claude session (claude.ai, Claude Desktop or Claude Code) and saved back through the MCP tool
`save_calendar_posts`. That keeps the server's API key out of the loop: the app's paid "Generate brief" call is
only a fallback. Every post is checked for NMC claim patterns before it is saved.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .planner import FUNNEL_STAGES, stage_of
from .regional import nmc_flags

MAX_POSTS_PER_SAVE = 20
_LONG = 6000  # longest text field Claude may send for one post (a long-video script)
AI_MARK = "AI-assisted content"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_calendar(plan: dict[str, Any], google: dict[str, Any], youtube: dict[str, Any] | None, *,
                 project_id: str, by: str | None, country: str, language: str) -> dict[str, Any]:
    """The planner result as a saved calendar: every post gets a short stable id Claude can refer to."""
    for n, item in enumerate(plan.get("items", []), start=1):
        item["id"] = f"p{n:03d}"
        item.setdefault("funnel_stage", stage_of(item.get("funnel")))
        item.setdefault("status", "Not started")
    keywords = [{**k, "source": "google"} for k in google.get("keywords", [])]
    seen = {k["keyword"] for k in keywords}
    keywords += [{**k, "group": "youtube", "source": "youtube"} for k in (youtube or {}).get("keywords", [])
                 if k["keyword"] not in seen]
    research = {k: google.get(k) for k in ("keyword", "region", "country", "language", "total_keywords", "counts",
                                           "intents", "requests", "people_also_ask", "warnings")}
    return {"id": uuid.uuid4().hex[:12], "project_id": project_id, "by": by, "created_at": _now(), "updated_at": _now(),
            "research": research, "youtube_total": (youtube or {}).get("total_keywords", 0),
            "seed": plan.get("seed"), "month": plan.get("month"), "region": plan.get("region"),
            "country": country, "language": language, "research_ids": [r for r in (google.get("id"),
                                                                                   (youtube or {}).get("id")) if r],
            "plan": {**plan, "country": country}, "keywords": keywords, "clusters": google.get("clusters", [])}


def progress(calendar: dict[str, Any]) -> dict[str, int]:
    items = calendar.get("plan", {}).get("items", [])
    done = sum(1 for i in items if (i.get("brief") or {}).get("content"))
    return {"total_posts": len(items), "written": done, "to_write": len(items) - done}


def summary(calendar: dict[str, Any]) -> dict[str, Any]:
    items = calendar.get("plan", {}).get("items", [])
    return {"id": calendar.get("id"), "project_id": calendar.get("project_id"), "by": calendar.get("by"),
            "created_at": calendar.get("created_at"), "updated_at": calendar.get("updated_at"),
            "seed": calendar.get("seed"), "month": calendar.get("month"), "region": calendar.get("region"),
            "funnel": {f: sum(1 for i in items if i.get("funnel_stage") == f) for f in FUNNEL_STAGES},
            "channels": sorted({i.get("channel_label") or i.get("channel") for i in items}), **progress(calendar)}


def post_view(item: dict[str, Any]) -> dict[str, Any]:
    """One post as Claude needs it to write: the slot, the keyword and what has been written so far."""
    keys = ("id", "date", "channel", "channel_label", "format", "funnel_stage", "keyword", "search_term", "title",
            "topic", "intent", "local", "hashtags", "kind", "event", "status")
    out = {k: item[k] for k in keys if item.get(k) not in (None, "", [])}
    flags = (item.get("nmc") or {}).get("flags")
    if flags:
        out["nmc_reframe"] = "This keyword invites a prohibited claim: keep the topic, write the compliant angle."
    out["written"] = bool((item.get("brief") or {}).get("content"))
    return out


# ---------------------------------------------------------------- what Claude writes, per format

FORMAT_GUIDE = {
    "Reel": "Instagram reel, 9:16, 30-40 s. `script`: 5-7 timed beats (scene '0-3s', '3-10s' ...), each with visual, "
            "voiceover and on_screen_text. `hook`: the line said in the first 3 seconds. `caption`: 2-4 short "
            "sentences. `hashtags`: 6-10.",
    "Short": "YouTube Short, 9:16, under 60 s: like a reel. `caption` is the Short's description.",
    "Carousel": "Instagram carousel, 4:5. `slides`: 5-8 slides (slide 1 = the hook, last = the CTA), each with a "
                "headline and one or two lines of text. `caption`: 2-4 sentences.",
    "Static post": "One 4:5 image. `on_screen_text`: the headline on the artwork. `caption`: 2-4 sentences.",
    "Long video": "YouTube video, 16:9, 6-10 min. `script`: 8-12 segments with timestamps as the scene "
                  "('00:00-00:30'). `on_screen_text`: the thumbnail text (max 5 words). `caption`: the video "
                  "description (first 2 lines carry the keyword). `hashtags`: 8-15 tags without '#'.",
    "Blog post": "Website article, 1,200-1,800 words when written. `hook`: the introduction paragraph. `outline`: "
                 "6-10 H2 sections (part = the H2, purpose = what it answers). `on_screen_text`: the SEO title "
                 "(max 60 characters). `caption`: the meta description (max 155 characters). `hashtags`: the "
                 "target and secondary keywords.",
    "Post": "Facebook post: `caption` of 3-6 sentences, `on_screen_text` for the image.",
    "Q&A post": "Facebook question-and-answer post: the question in `hook`, the answer in `caption`.",
    "Update post": "Google Business Profile update: `caption` max 1,500 characters, factual (class B), with the "
                   "centre's address and timings from the clinic facts.",
    "Festive greeting": "Class C greeting: wishes only. No offer, CTA, services, doctor or booking contact. "
                        "`on_screen_text` + short `caption`; `cta` empty.",
    "Greeting": "Class C greeting: wishes only. No offer, CTA, services, doctor or booking contact.",
    "Awareness post": "Class A public-health awareness for the day: facts with a source, no promotion.",
}
FUNNEL_GUIDE = {
    "TOFU": "Awareness (class A): explain and educate in plain words; answer the search; no selling. CTA: save, "
            "share or ask a question in the comments.",
    "MOFU": "Consideration (class A/B): help people understand options, steps, tests, cost factors and what to "
            "ask a doctor. CTA: read the guide or ask a question.",
    "BOFU": "Decision (class B): factual institution information for people ready to act: which centre, services, "
            "timings, how to book a consultation, using only the clinic facts. No offers, guarantees, success "
            "rates or doctor promotion. CTA: book a consultation with the contact from the clinic facts.",
}


def brief_guide(project: dict[str, Any], system_rules: str) -> dict[str, Any]:
    """Everything Claude needs to write the posts the way the app's own brief generator would."""
    return {
        "brand": project.get("brand_name") or project.get("name"),
        "specialty": project.get("specialty"), "specialist": project.get("specialist"),
        "website": project.get("website"),
        "clinic_facts": project.get("clinic_facts") or "Not set: use [PLACEHOLDER]s for address, phone and timings.",
        "nmc_rules": system_rules,
        "funnel_stages": FUNNEL_GUIDE,
        "formats": FORMAT_GUIDE,
        "fields": {
            "item_id": "The post id from the calendar (p001 ...). Required.",
            "title": "Final post title (optional: keeps the planned title when left out).",
            "hook": "Opening line / introduction.",
            "script": "List of beats {scene, visual, voiceover, on_screen_text} for reels, shorts and videos.",
            "outline": "List of sections {part, purpose} for blog posts.",
            "slides": "List of {slide, headline, text} for carousels.",
            "on_screen_text": "Artwork headline, thumbnail text or SEO title.",
            "caption": f"Caption, video description or meta description. Social captions end with '{AI_MARK}'.",
            "hashtags": "List of hashtags, tags or keywords.",
            "cta": "Call to action allowed for the funnel stage (empty for greetings).",
            "language": "Language plan, e.g. 'Hinglish VO + English captions' or 'Bengali with English captions'.",
            "image_prompt": "Prompt for the artwork or thumbnail, with the AI source mark and no real faces.",
            "notes": "Production and review notes (shots, B-roll, what a reviewer must check).",
            "content_class": "A, B or C (see nmc_rules).",
            "placeholders": "Every [PLACEHOLDER] the team must fill before posting.",
        },
        "how": "Write posts in batches of up to 20 with save_calendar_posts. A post with an NMC claim pattern is "
               "refused with the reason: rewrite it and send it again. Then call get_calendar_export_link.",
    }


def _clean(value: Any, limit: int = 1000) -> str:
    return re.sub(r"[ \t]+", " ", str(value or "")).strip()[:limit]


def _items(value: Any, keys: tuple[str, ...], limit: int = 20) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    out = []
    for raw in value[:limit]:
        if isinstance(raw, dict):
            row = {k: _clean(raw.get(k), _LONG if k in ("voiceover", "text", "purpose") else 1000) for k in keys}
        else:
            row = {keys[0]: "", keys[1]: _clean(raw, _LONG), **{k: "" for k in keys[2:]}}
        if any(row.values()):
            out.append(row)
    return out


def build_content(post: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Claude's post in the brief shape the app and the Excel export already read."""
    social = item.get("channel") in {"instagram", "youtube", "facebook"}
    caption = _clean(post.get("caption"), _LONG)
    if social and caption and AI_MARK.lower() not in caption.lower():
        caption = f"{caption}\n\n{AI_MARK}"
    hashtags = post.get("hashtags") if isinstance(post.get("hashtags"), list) else str(post.get("hashtags") or "").split()
    placeholders = [p for p in (post.get("placeholders") or []) if isinstance(p, str)][:20]
    found = sorted(set(re.findall(r"\[[A-Z][A-Za-z0-9 /_&.-]{1,40}\]", json.dumps(post, ensure_ascii=False))))
    placeholders = list(dict.fromkeys(placeholders + found))
    slides = _items(post.get("slides"), ("slide", "headline", "text"))
    return {
        "content_class": _clean(post.get("content_class"), 1).upper() or ("B" if item.get("funnel_stage") == "BOFU" else "A"),
        "title": _clean(post.get("title"), 200) or item.get("title"),
        "hook_options": [{"english": _clean(post.get("hook"), _LONG), "regional": "", "back_translation": ""}]
        if post.get("hook") else [],
        "script": _items(post.get("script"), ("scene", "visual", "voiceover", "on_screen_text"), 30),
        "outline": _items(post.get("outline"), ("part", "purpose")),
        "hashtags": [_clean(h, 80) for h in hashtags if _clean(h, 80)][:30],
        "language_plan": _clean(post.get("language"), 200),
        "visual_direction": {"look_and_feel": _clean(post.get("notes"), 2000)} if post.get("notes") else {},
        "creative": {"headline": _clean(post.get("on_screen_text"), 300), "body_copy": caption,
                     "cta_line": _clean(post.get("cta"), 300), "image_prompt": _clean(post.get("image_prompt"), 2000),
                     "slides": slides},
        "compliance": {"verdict": "AMBER" if placeholders else "GREEN",
                       "notes": "Written by Claude over MCP; NMC claim patterns checked on save.",
                       "human_approval": ([f"Fill {p}" for p in placeholders]
                                          + ["Medical review and NMC sign-off by a named reviewer"])},
    }


def _texts(content: dict[str, Any]) -> list[str]:
    cr = content.get("creative") or {}
    out = [content.get("title") or "", cr.get("headline", ""), cr.get("body_copy", ""), cr.get("cta_line", "")]
    out += [h.get("english", "") for h in content.get("hook_options", [])]
    out += [v for b in content.get("script", []) for v in b.values()]
    out += [v for o in content.get("outline", []) for v in o.values()]
    out += [v for s in cr.get("slides", []) for v in s.values()]
    return [t for t in out if t]


def apply_posts(calendar: dict[str, Any], posts: list[Any], *, by: str | None) -> dict[str, Any]:
    """Save Claude's posts into the calendar. Posts with an NMC claim pattern are refused with the reason."""
    items = {i.get("id"): i for i in calendar.get("plan", {}).get("items", [])}
    saved, refused = [], []
    for post in posts[:MAX_POSTS_PER_SAVE]:
        if not isinstance(post, dict) or str(post.get("item_id")) not in items:
            refused.append({"item_id": post.get("item_id") if isinstance(post, dict) else None,
                            "reason": "Unknown item_id: use the post ids from get_calendar."})
            continue
        item = items[str(post["item_id"])]
        content = build_content(post, item)
        if not any((content["hook_options"], content["script"], content["outline"], content["creative"]["body_copy"],
                    content["creative"]["slides"])):
            refused.append({"item_id": item["id"], "reason": "Nothing to save: send at least a hook, script, "
                                                             "outline, slides or caption."})
            continue
        hits = {(f["issue"], f["match"].lower()): f for t in _texts(content) for f in nmc_flags(t)}
        if hits:
            refused.append({"item_id": item["id"], "reason": "NMC claim pattern(s): rewrite these and send again.",
                            "issues": [{"issue": f["issue"], "words": f["match"]} for f in hits.values()]})
            continue
        item["brief"] = {"content": content, "model": "claude (MCP)", "by": by, "written_at": _now()}
        if content["title"]:
            item["title"] = content["title"]
        if item.get("status") in (None, "", "Not started", "Planned"):
            item["status"] = "Scripted"
        saved.append(item["id"])
    if saved:
        calendar["updated_at"] = _now()
    return {"saved": saved, "refused": refused, **progress(calendar)}


STATUSES = ("Not started", "Scripted", "Shot / Written", "Edited", "NMC & medical approved", "Published")
MAX_BRIEF_BYTES = 200_000
MAX_ARTICLE_BYTES = 400_000


def update_item(calendar: dict[str, Any], item_id: str, changes: dict[str, Any], *, by: str | None) -> dict[str, Any]:
    """Apply a teammate's edit to one post (date, title, status, owner, brief, blog article). Raises ValueError."""
    item = next((i for i in calendar.get("plan", {}).get("items", []) if i.get("id") == item_id), None)
    if item is None:
        raise LookupError("post not found")
    month = str(calendar.get("month") or "")
    if "date" in changes:
        date = str(changes["date"] or "")
        if not re.fullmatch(r"20\d\d-\d\d-\d\d", date) or not date.startswith(month):
            raise ValueError(f"Pick a date in {month}.")
        item["date"] = date
        calendar["plan"]["items"].sort(key=lambda i: str(i.get("date", "")))
    if "title" in changes:
        title = _clean(changes["title"], 200)
        if not title:
            raise ValueError("The title can't be empty.")
        item["title"] = title
    if "status" in changes:
        if changes["status"] not in STATUSES:
            raise ValueError("Unknown status.")
        item["status"] = changes["status"]
    if "owner" in changes:
        item["owner"] = _clean(changes["owner"], 80)
    for key, limit in (("brief", MAX_BRIEF_BYTES), ("blog_article", MAX_ARTICLE_BYTES)):
        if key in changes:
            value = changes[key]
            if value is not None and (not isinstance(value, dict) or len(json.dumps(value, ensure_ascii=False)) > limit):
                raise ValueError(f"The {key.replace('_', ' ')} is too large or not valid.")
            if value is None:
                item.pop(key, None)
            else:
                item[key] = {**value, "saved_by": by, "saved_at": _now()}
                if key == "brief" and item.get("status") in (None, "", "Not started", "Planned"):
                    item["status"] = "Scripted"
    item["updated_by"], item["updated_at"] = by, _now()
    calendar["updated_at"] = _now()
    return item


class CalendarStore:
    """PostgreSQL table `calendars`, or JSON files under data/calendars (memory only when neither)."""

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

    def save(self, calendar: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.table is not None:
                self.table.put(calendar["id"], calendar, summary(calendar))
            else:
                self._mem[calendar["id"]] = calendar
                if self.folder:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    (self.folder / f"{calendar['id']}.json").write_text(json.dumps(calendar, ensure_ascii=False),
                                                                        encoding="utf-8")
        return calendar

    def get(self, calendar_id: str) -> dict[str, Any] | None:
        if not re.fullmatch(r"[0-9a-f]{12}", calendar_id or ""):
            return None
        found = self.table.get(calendar_id) if self.table is not None else self._mem.get(calendar_id)
        return json.loads(json.dumps(found)) if found is not None else None  # callers edit their own copy

    def list(self, project_id: str, default_project: str | None = None) -> list[dict[str, Any]]:
        mine = lambda pid: (pid or default_project) == project_id  # noqa: E731
        if self.table is not None:
            rows = [m for _, m in self.table.list_meta(1000) if m and mine(m.get("project_id"))]
        else:
            rows = [summary(c) for c in self._mem.values() if mine(c.get("project_id"))]
        return sorted(rows, key=lambda r: r.get("created_at") or "", reverse=True)

    def delete(self, calendar_id: str) -> bool:
        with self._lock:
            if self.table is not None:
                return self.table.delete(calendar_id)
            found = self._mem.pop(calendar_id, None) is not None
            if found and self.folder:
                (self.folder / f"{calendar_id}.json").unlink(missing_ok=True)
            return found
