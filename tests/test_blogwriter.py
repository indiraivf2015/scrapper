"""Blog articles for blog slots: human-voice check, one rewrite when the draft sounds machine-written."""

import asyncio
import json
from types import SimpleNamespace

from seo_connect import blogwriter
from seo_connect.blogwriter import style_tells, write_blog
from seo_connect.config import Settings


def article(body: str) -> dict:
    return {"meta_title": "IVF in Kolkata: what the first visit involves", "meta_description": "What happens at a first IVF visit.",
            "slug": "ivf-first-visit-kolkata", "h1": "What happens at your first IVF visit", "body_markdown": body,
            "faq": [{"question": "How long is the first visit?", "answer": "Usually an hour or two, with tests booked for later."}],
            "image": {"direction": "Calm clinic corridor, no faces. AI-generated image mark.", "alt_text": "Clinic corridor"},
            "placeholders": ["[INSTITUTION NAME]"], "internal_links": [], "compliance": {"verdict": "AMBER", "notes": "Fill name."}}


class FakeStream:
    def __init__(self, payload):
        self.payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_final_message(self):
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(self.payload))])


class FakeClient:
    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(kwargs)
        return FakeStream(self.payloads.pop(0))


SLOT = {"date": "2026-12-08", "format": "Blog post", "title": "What happens at your first IVF visit",
        "target_keyword": "first ivf visit", "language": "English",
        "deliverable": {"objective": "Reduce anxiety before the first visit", "allowed_cta": "Consult a specialist"}}
CTX = {"month": "2026-12", "territory": "Kolkata, West Bengal"}


def test_style_tells_finds_machine_phrasing():
    bad = "Let's delve into this. Moreover, it's important to note that IVF is not just a treatment, but a journey."
    found = " ".join(style_tells(bad))
    assert "delve" in found and "important to note" in found and "Moreover" in found and "not just" in found
    assert style_tells("Your first visit is mostly talking. Bring old reports and a list of questions.") == []


def test_machine_sounding_draft_is_rewritten_once(monkeypatch):
    monkeypatch.setattr(blogwriter, "CACHE_TABLE", None)
    draft = article("## What happens first?\n\nLet's delve into it. In today's world, IVF plays a key role.")
    clean = article("## What happens first?\n\nYou'll talk with the doctor about your history and bring old reports.")
    client = FakeClient(draft, clean)
    settings = Settings(anthropic_api_key="test", brand_name="Indira IVF")
    out = asyncio.run(write_blog(settings, SLOT, CTX, client=client))
    assert len(client.calls) == 2 and out["revised"] is True and out["style_check"] == []
    assert "delve" in client.calls[1]["messages"][0]["content"]  # the rewrite names the exact phrases
    assert "IVF and fertility care" in client.calls[0]["system"]  # project field filled into the prompt
    assert out["word_count"] > 5 and out["format"] == "Blog post"


def test_clean_draft_is_not_rewritten(monkeypatch):
    monkeypatch.setattr(blogwriter, "CACHE_TABLE", None)
    client = FakeClient(article("## What happens first?\n\nYou'll talk with the doctor and bring old reports."))
    out = asyncio.run(write_blog(Settings(anthropic_api_key="test"), SLOT, CTX, client=client))
    assert len(client.calls) == 1 and out["revised"] is False
