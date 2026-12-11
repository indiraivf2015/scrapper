"""Deliverable brief: request building and the post-generation NMC check, with a fake Claude client."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from seo_connect import Settings
from seo_connect.scriptgen import ScriptGenError, build_request, generate_content

ITEM = {"date": "2026-12-08", "channel": "instagram", "channel_label": "Instagram", "format": "Reel",
        "keyword": "ivf success rate in kolkata", "title": "What Affects IVF Outcomes?", "intent": "informational",
        "funnel": "awareness", "hashtags": ["#ivf"]}


def content(caption: str, verdict: str = "GREEN") -> dict:
    """A brief whose caption direction is `caption`; its avoid list names banned words on purpose."""
    return {"content_class": "A", "title": "t", "objective": "o", "audience": "a", "regional_angle": "Kolkata",
            "language_plan": "Bengali", "hook_options": [{"english": "h", "regional": "", "back_translation": ""}],
            "key_messages": [], "questions_to_answer": [], "outline": [], "must_include": [],
            "avoid": ["'best', '100% success', testimonials"],
            "visual_direction": {"canvas": "1080x1920", "look_and_feel": "warm", "motifs": [],
                                 "exclusions": ["no pink/blue gender cues"], "ai_mark": "AI-generated image",
                                 "alt_text": "x"},
            "caption_direction": caption, "hashtags": ["#FertilityAwareness"], "allowed_cta": "none",
            "sources_to_cite": [], "kpis": [],
            "compliance": {"verdict": verdict, "notes": "", "checklist": [], "human_approval": []}}


class FakeClient:
    def __init__(self, payload: dict, stop_reason: str = "end_turn"):
        self.calls = []

        async def create(**kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(stop_reason=stop_reason, model="claude-opus-5-5",
                                   content=[SimpleNamespace(type="text", text=json.dumps(payload))],
                                   usage=SimpleNamespace(input_tokens=10, output_tokens=20))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create))


def test_request_carries_region_language_festivals_and_keyword_flags():
    prompt = build_request(ITEM, month="2026-12", region="Salt Lake Kolkata", country="in", brand=None)
    brief = json.loads(prompt.split("\n\n", 1)[1])
    assert brief["location"]["state"] == "West Bengal" and brief["regional_language"] == "Bengali"
    assert any("Christmas" in e for e in brief["festivals_and_days_this_month"])
    assert brief["keyword_claim_flags"] and brief["institution_name"] == "[INSTITUTION NAME]"


def test_post_check_downgrades_green_when_copy_contains_a_claim():
    client = FakeClient(content("Kolkata's best IVF care. AI-assisted content"))
    result = asyncio.run(generate_content(Settings(), ITEM, month="2026-12", region="Kolkata", client=client))
    assert result["auto_check"] and result["content"]["compliance"]["verdict"] == "AMBER"
    call = client.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema" and call["fallbacks"] == "default"


def test_clean_copy_stays_green_and_errors_are_user_facing():
    ok = asyncio.run(generate_content(Settings(), ITEM, month="2026-12", region="Kolkata",
                                      client=FakeClient(content("How IVF works, step by step. AI-assisted content"))))
    assert ok["auto_check"] == [] and ok["content"]["compliance"]["verdict"] == "GREEN"
    with pytest.raises(ScriptGenError, match="ANTHROPIC_API_KEY"):
        asyncio.run(generate_content(replace(Settings(), anthropic_api_key=None), ITEM, month=None, region=None))
    with pytest.raises(ScriptGenError, match="declined"):
        asyncio.run(generate_content(Settings(), ITEM, month=None, region=None,
                                     client=FakeClient(content("x"), stop_reason="refusal")))


def test_ai_assistant_questions_are_labelled_estimated_and_exported():
    from seo_connect.aiquestions import ai_assistant_questions
    from seo_connect.export import answersocrates_rows

    payload = {"questions": [
        {"question": "I'm 38, is IVF still worth trying?", "stage": "exploring", "label": "TOFU", "why_people_ask": "age"},
        {"question": "Which is the best IVF centre in Kolkata?", "stage": "deciding", "label": "Local", "why_people_ask": "choice"},
        {"question": "I'm 38, is IVF still worth trying?", "stage": "exploring", "label": "TOFU", "why_people_ask": "dup"},
    ]}
    out = asyncio.run(ai_assistant_questions(Settings(), "ivf", "in", "Kolkata", client=FakeClient(payload)))
    assert len(out["questions"]) == 2 and all(q["estimated"] for q in out["questions"])
    assert out["questions"][1]["nmc_note"]  # "best" flagged
    rows = answersocrates_rows([{"source": "google", "keywords": [], "ai_questions": out}])
    assert {r["type"] for r in rows} == {"ai assistants (estimated)"}


def test_brief_and_draft_are_two_small_requests_and_a_failed_draft_keeps_the_brief():
    """One schema with both was too large for the API to compile; each request now has its own."""
    from seo_connect.scriptgen import DRAFT_SCHEMA, OUTPUT_SCHEMA

    draft = {"script": [{"scene": "0-3s Hook", "voiceover": "v", "on_screen_text": "o", "visual": "x"}],
             "creative": {"headline": "h", "body_copy": "b. AI-assisted content", "cta_line": "c",
                          "image_prompt": "p", "slides": []}}
    replies = [json.dumps(content("How IVF works. AI-assisted content")), json.dumps(draft)]
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(stop_reason="end_turn", model="claude-opus-5-5",
                               content=[SimpleNamespace(type="text", text=replies[len(calls) - 1])],
                               usage=SimpleNamespace(input_tokens=10, output_tokens=20))

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    out = asyncio.run(generate_content(Settings(), ITEM, month="2026-12", region="Kolkata", client=client))
    assert [c["output_config"]["format"]["schema"] for c in calls] == [OUTPUT_SCHEMA, DRAFT_SCHEMA]
    assert "script" not in OUTPUT_SCHEMA["properties"] and "THE BRIEF" in calls[1]["messages"][0]["content"]
    assert out["content"]["script"][0]["scene"] == "0-3s Hook" and out["usage"]["output_tokens"] == 40

    replies[1] = "not json"  # the draft fails: the brief still comes back, with the reason
    calls.clear()
    out = asyncio.run(generate_content(Settings(), ITEM, month="2026-12", region="Kolkata", client=client))
    assert out["content"]["title"] == "t" and "malformed" in out["content"]["draft_error"]
