"""Content calendars written by Claude over MCP: funnel mix, saving posts, NMC refusals, export (offline)."""

from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from seo_connect.accounts import UserStore
from seo_connect.calendars import apply_posts
from seo_connect.config import Settings
from seo_connect.planner import normalise_mix, stage_quotas
from server import create_app
from tests.test_mcp import PW, call, rpc, token_for
from tests.test_planner import suggest


def test_stage_quotas_add_up_and_follow_the_mix():
    mix = normalise_mix({"TOFU": 40, "MOFU": 35, "BOFU": 25})
    for count in (1, 3, 8, 13, 31):
        q = stage_quotas(count, mix)
        assert sum(q.values()) == count
    assert stage_quotas(20, mix) == {"TOFU": 8, "MOFU": 7, "BOFU": 5}
    assert normalise_mix({}) == normalise_mix(None) == mix  # empty = the default 40 / 35 / 25
    assert stage_quotas(10, normalise_mix({"BOFU": 100})) == {"TOFU": 0, "MOFU": 0, "BOFU": 10}


@pytest.fixture
def app(tmp_path):
    users = UserStore(tmp_path / "users.json")
    users.create(email="mk@x.com", name="Mona Marketer", password=PW, roles=["marketer"],
                 projects=["indira-ivf", "abha-surgy"])
    users.create(email="vw@x.com", name="Vera Viewer", password=PW, roles=["viewer"], projects=["abha-surgy"])
    application = create_app(Settings(), allowed_hosts=["testserver"], users_file=tmp_path / "users.json",
                             roles_file=tmp_path / "roles.json", projects_file=tmp_path / "projects.json",
                             audits_dir=tmp_path / "audits", transport=httpx.MockTransport(suggest))

    def signed_in(email):
        c = TestClient(application)
        assert c.post("/api/auth/login", json={"email": email, "password": PW}).status_code == 200
        return c
    return signed_in, application


def reel_post(item_id, **extra):
    return {"item_id": item_id, "hook": "IVF kya hota hai? 30 second mein samjhiye.",
            "script": [{"scene": "0-3s", "visual": "Counsellor to camera", "voiceover": "IVF kya hota hai?",
                        "on_screen_text": "IVF = In Vitro Fertilisation"},
                       {"scene": "3-12s", "visual": "Simple animation", "voiceover": "Egg aur sperm lab mein milte hain.",
                        "on_screen_text": "Lab fertilisation"}],
            "caption": "IVF, in simple words. Outcomes vary by individual; consult a qualified fertility specialist.",
            "hashtags": ["#IVF", "#FertilityCare"], "cta": "Questions? Ask in the comments.",
            "language": "Hinglish VO + English captions", "notes": "No real patients.", **extra}


def test_claude_builds_writes_and_exports_a_calendar_over_mcp(app):
    signed_in, application = app
    mona = signed_in("mk@x.com")
    token = token_for(mona)
    claude = TestClient(application)

    tools = {t["name"]: t for t in rpc(claude, token, "tools/list")["result"]["tools"]}
    assert {"run_keyword_research", "create_calendar", "list_calendars", "get_calendar", "save_calendar_posts",
            "get_calendar_export_link"} <= set(tools)
    assert tools["save_calendar_posts"]["annotations"]["readOnlyHint"] is False
    assert tools["get_calendar"]["annotations"]["readOnlyHint"] is True

    err, research = call(claude, token, "run_keyword_research", keyword="IVF", project="abha-surgy")
    assert not err and research["total_keywords"] > 0 and set(research["top_keywords_by_funnel"]) == {"TOFU", "MOFU", "BOFU"}

    err, cal = call(claude, token, "create_calendar", keyword="IVF", month="2026-12", project="abha-surgy",
                    cadence={"instagram": 3, "blog": 2}, funnel_mix={"TOFU": 50, "MOFU": 30, "BOFU": 20})
    assert not err, cal
    assert cal["project"] == "abha-surgy" and cal["to_write"] == cal["total_posts"] == len(cal["posts"]) > 0
    posts = cal["posts"]
    assert posts and all(p["id"].startswith("p") and p["funnel_stage"] in {"TOFU", "MOFU", "BOFU"} for p in posts)
    assert cal["funnel_mix"] == {"TOFU": 50, "MOFU": 30, "BOFU": 20}
    guide = cal["guide"]
    assert guide["brand"] == "Abha Surgy Centre" and "Behala" in guide["clinic_facts"]
    assert "NMC" in guide["nmc_rules"] and set(guide["funnel_stages"]) == {"TOFU", "MOFU", "BOFU"}

    # the calendar is saved in Abha's project only
    err, listed = call(claude, token, "list_calendars", project="abha-surgy")
    assert [c["id"] for c in listed["items"]] == [cal["id"]]
    err, other = call(claude, token, "get_calendar", id=cal["id"], project="indira-ivf")
    assert err and "No calendar" in other

    first, second = posts[0]["id"], posts[1]["id"]
    err, saved = call(claude, token, "save_calendar_posts", id=cal["id"], project="abha-surgy", posts=[
        reel_post(first),
        reel_post(second, caption="The best IVF centre with 100% success."),  # NMC claim: refused
        {"item_id": "p999", "caption": "x"},
    ])
    assert not err and saved["saved"] == [first]
    refused = {r["item_id"]: r for r in saved["refused"]}
    assert "NMC" in refused[second]["reason"] and refused[second]["issues"]
    assert "Unknown item_id" in refused["p999"]["reason"]
    assert saved["written"] == 1 and second in saved["next_to_write"]

    err, full = call(claude, token, "get_calendar", id=cal["id"], project="abha-surgy", include_content=True,
                     include_guide=False)
    assert "guide" not in full and full["written"] == 1
    content = full["content"][first]
    assert content["hook_options"][0]["english"].startswith("IVF kya hota hai")
    if posts[0]["channel"] in {"instagram", "youtube", "facebook"}:
        assert content["creative"]["body_copy"].endswith("AI-assisted content")

    err, link = call(claude, token, "get_calendar_export_link", id=cal["id"], project="abha-surgy")
    assert link["url"].startswith("http://testserver/api/calendars/") and link["url"].endswith("?project=abha-surgy")

    xlsx = mona.get(link["url"].removeprefix("http://testserver"))
    assert xlsx.status_code == 200, xlsx.text
    wb = load_workbook(BytesIO(xlsx.content))
    rows = list(wb["Calendar"].iter_rows(values_only=True))
    head = rows[0]
    written = next(dict(zip(head, r)) for r in rows[1:] if r[head.index("Hook / Intro")])
    assert written["Script / Outline"].startswith("0-3s | Counsellor to camera | VO: IVF kya hota hai?")
    assert written["Status"] == "Scripted" and written["CTA"] == "Questions? Ask in the comments."


def test_viewer_can_read_but_not_write_calendars(app):
    signed_in, application = app
    vera = signed_in("vw@x.com")
    token = token_for(vera)
    names = {t["name"] for t in rpc(TestClient(application), token, "tools/list")["result"]["tools"]}
    assert "create_calendar" not in names and "save_calendar_posts" not in names


def test_web_plan_is_saved_as_a_calendar(app):
    signed_in, _ = app
    mona = signed_in("mk@x.com")
    res = mona.post("/api/plan", json={"keyword": "IVF", "country": "in", "month": "2026-12",
                                       "cadence": {"instagram": 2, "blog": 1}, "funnel_mix": {"TOFU": 60, "MOFU": 40}},
                    headers={"X-Project": "indira-ivf"})
    assert res.status_code == 200, res.text
    cal_id = res.json()["calendar_id"]
    assert res.json()["plan"]["funnel_mix"] == {"TOFU": 60, "MOFU": 40, "BOFU": 0}
    listed = mona.get("/api/calendars", headers={"X-Project": "indira-ivf"}).json()["items"]
    assert listed[0]["id"] == cal_id
    assert mona.get(f"/api/calendars/{cal_id}", headers={"X-Project": "abha-surgy"}).status_code == 404
    assert mona.post("/api/plan", json={"keyword": "IVF", "month": "2026-12", "funnel_mix": {"XOFU": 5}}).status_code == 422


def test_save_refuses_empty_posts():
    cal = {"plan": {"items": [{"id": "p001", "channel": "blog", "title": "t", "funnel_stage": "TOFU"}]}}
    out = apply_posts(cal, [{"item_id": "p001"}], by="x")
    assert out["saved"] == [] and "Nothing to save" in out["refused"][0]["reason"]
    out = apply_posts(cal, [{"item_id": "p001", "hook": "Intro", "outline": [{"part": "H2: What is IVF?",
                                                                            "purpose": "Define it"}],
                             "on_screen_text": "What Is IVF? [CITY] guide", "caption": "Meta description"}], by="x")
    item = cal["plan"]["items"][0]
    assert out["saved"] == ["p001"] and item["brief"]["content"]["compliance"]["verdict"] == "AMBER"
    assert "AI-assisted" not in item["brief"]["content"]["creative"]["body_copy"]  # blogs: meta description as is
    assert any("[CITY]" in h for h in item["brief"]["content"]["compliance"]["human_approval"])


def test_team_edits_a_saved_calendar_post_and_viewers_cannot(app):
    signed_in, application = app
    mona = signed_in("mk@x.com")
    err, cal = call(TestClient(application), token_for(mona), "create_calendar", keyword="IVF", month="2026-12",
                    project="abha-surgy", cadence={"instagram": 2})
    assert not err, cal
    post_id = cal["posts"][0]["id"]
    url = f"/api/calendars/{cal['id']}/items/{post_id}"
    abha = {"X-Project": "abha-surgy"}

    r = mona.patch(url, json={"status": "Edited", "owner": "Riya", "date": "2026-12-20"}, headers=abha)
    assert r.status_code == 200, r.text
    saved = mona.get(f"/api/calendars/{cal['id']}", headers=abha).json()
    item = next(i for i in saved["plan"]["items"] if i["id"] == post_id)
    assert (item["status"], item["owner"], item["date"], item["updated_by"]) == ("Edited", "Riya", "2026-12-20", "Mona Marketer")

    assert mona.patch(url, json={"date": "2027-01-02"}, headers=abha).status_code == 400  # outside the month
    assert mona.patch(url, json={"status": "Done-ish"}, headers=abha).status_code == 400
    assert mona.patch(url, json={"colour": "red"}, headers=abha).status_code == 422  # unknown fields refused
    assert mona.patch(url, json={"status": "Scripted"}, headers={"X-Project": "indira-ivf"}).status_code == 404  # other brand
    assert signed_in("vw@x.com").patch(url, json={"status": "Scripted"}, headers=abha).status_code == 403
