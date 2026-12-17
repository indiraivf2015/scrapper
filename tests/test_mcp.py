"""Claude access: personal tokens and the read-only MCP server (offline)."""

import httpx
import pytest
from fastapi.testclient import TestClient

from seo_connect.accounts import UserStore
from seo_connect.campaigns import CampaignStore, prepare
from seo_connect.config import Settings
from server import create_app

PW = "Passw0rd-123"
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}


@pytest.fixture
def app(tmp_path):
    users = UserStore(tmp_path / "users.json")
    users.create(email="mk@x.com", name="Mona Marketer", password=PW, roles=["marketer"], projects=["indira-ivf"])
    users.create(email="vw@x.com", name="Vera Viewer", password=PW, roles=["viewer"], projects=["abha-surgy"])
    application = create_app(Settings(), allowed_hosts=["testserver"], users_file=tmp_path / "users.json",
                             roles_file=tmp_path / "roles.json", projects_file=tmp_path / "projects.json",
                             audits_dir=tmp_path / "audits",
                             transport=httpx.MockTransport(lambda r: httpx.Response(404)))

    def signed_in(email):
        c = TestClient(application)
        assert c.post("/api/auth/login", json={"email": email, "password": PW}).status_code == 200
        return c
    return signed_in, application, tmp_path


def token_for(client) -> str:
    made = client.post("/api/tokens", json={"name": "Claude Desktop"}).json()
    assert made["token"].startswith("sc_") and made["mcp_url"].endswith("/mcp")
    return made["token"]


def rpc(client, token, method, params=None, mid=2):
    res = client.post("/mcp", json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}},
                      headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200, res.text
    return res.json()


def call(client, token, tool, **args):
    import json
    out = rpc(client, token, "tools/call", {"name": tool, "arguments": args})["result"]
    return out["isError"], (json.loads(out["content"][0]["text"]) if not out["isError"] else out["content"][0]["text"])


def test_mcp_needs_a_valid_token(app):
    signed_in, application, _ = app
    anon = TestClient(application)
    assert anon.post("/mcp", json=INIT).status_code == 401
    assert anon.post("/mcp", json=INIT, headers={"Authorization": "Bearer sc_nope"}).status_code == 401
    assert anon.get("/mcp").status_code == 405


def test_handshake_tools_and_reading_saved_data(app):
    signed_in, application, tmp_path = app
    mona = signed_in("mk@x.com")
    token = token_for(mona)
    claude = TestClient(application)  # no cookie: the token alone

    init = claude.post("/mcp", json=INIT, headers={"Authorization": f"Bearer {token}"}).json()["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["capabilities"]["tools"] is not None
    info = init["serverInfo"]
    assert info["title"] == "SEO Connect" and info["icons"][0]["src"].startswith("data:image/png;base64,")
    assert info["icons"][0]["sizes"] == ["64x64"] and len(info["icons"]) == 1  # http test host: no URL icon
    assert claude.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                       headers={"Authorization": f"Bearer {token}"}).status_code == 202

    names = {t["name"] for t in rpc(claude, token, "tools/list")["result"]["tools"]}
    assert {"list_projects", "get_blog_plan", "get_campaign", "get_keyword_research", "get_social_listening",
            "get_google_trends", "get_trending_now"} <= names

    err, projects = call(claude, token, "list_projects")
    assert not err and [p["id"] for p in projects["projects"]] == ["indira-ivf"]

    # a saved campaign in Mona's project, one in a project she can't open
    store = CampaignStore(folder=tmp_path / "campaigns")
    mine = store.save(prepare({"month": "2027-01", "channel": "instagram", "territory": {"label": "Udaipur"},
                               "plan": {"items": [{"funnel": "TOFU"}], "ad_groups": []}}, project_id="indira-ivf", by="Mona"))
    other = store.save(prepare({"plan": {"items": []}}, project_id="abha-surgy", by="x"))
    application2 = create_app(Settings(), allowed_hosts=["testserver"], users_file=tmp_path / "users.json",
                              roles_file=tmp_path / "roles.json", projects_file=tmp_path / "projects.json",
                              audits_dir=tmp_path / "audits")  # reloads the saved files
    claude = TestClient(application2)
    err, listed = call(claude, token, "list_campaigns")
    assert not err and [c["id"] for c in listed["items"]] == [mine["id"]] and listed["items"][0]["funnel"]["TOFU"] == 1
    err, full = call(claude, token, "get_campaign", id=mine["id"])
    assert not err and full["territory"]["label"] == "Udaipur"
    err, msg = call(claude, token, "get_campaign", id=other["id"])
    assert err and "No campaign" in msg
    err, msg = call(claude, token, "list_campaigns", project="abha-surgy")
    assert err and "list_projects" in msg

    bad = rpc(claude, token, "tools/call", {"name": "get_campaign", "arguments": {}})
    assert bad["error"]["code"] == -32602


def test_permissions_follow_the_account_and_revoking_stops_the_token(app):
    signed_in, application, _ = app
    vera = signed_in("vw@x.com")  # Viewer: can view Trends but not run Google Trends queries
    token = token_for(vera)
    names = {t["name"] for t in rpc(TestClient(application), token, "tools/list")["result"]["tools"]}
    assert "get_trending_now" in names and "get_google_trends" not in names
    err, msg = call(TestClient(application), token, "get_google_trends", keywords=["ivf"])
    assert err and "permission" in msg

    item = vera.get("/api/tokens").json()["items"][0]
    assert item["name"] == "Claude Desktop" and "user_id" not in item and len(item["hint"]) == 4
    assert vera.post("/api/tokens/revoke", json={"id": item["id"]}).status_code == 204
    assert TestClient(application).post("/mcp", json=INIT, headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_tokens_are_stored_hashed(app, tmp_path):
    signed_in, _, base = app
    token = token_for(signed_in("mk@x.com"))
    assert token not in (base / "api_tokens.json").read_text(encoding="utf-8")
