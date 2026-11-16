"""Roles & permissions (marketing-agent model) and Meta-style projects (offline)."""

import re

import httpx
import pytest
from fastapi.testclient import TestClient

from seo_connect import rbac
from seo_connect.accounts import UserStore, upgrade
from seo_connect.config import Settings
from seo_connect.projects import ProjectStore, project_settings
from server import _PUBLIC_API, create_app

PW = "Passw0rd-123"
BASE = Settings(brand_name="Indira IVF", meta_page_access_token="ENV_PAGE_TOKEN_FOR_INDIRA_ONLY_0000",
                reddit_username="indira_official", reddit_password="x")


@pytest.fixture
def app(tmp_path):
    users = UserStore(tmp_path / "users.json")
    for email, name, roles, projects in (
        ("boss@x.com", "Boss Super", ["super_admin"], ["*"]),
        ("adm@x.com", "Adi Admin", ["admin"], ["*"]),
        ("mk@x.com", "Mona Marketer", ["marketer"], ["indira-ivf"]),
        ("rv@x.com", "Ravi Reviewer", ["reviewer"], ["*"]),
        ("vw@x.com", "Vera Viewer", ["viewer"], ["abha-surgy"]),
    ):
        users.create(email=email, name=name, password=PW, roles=roles, projects=projects)
    application = create_app(BASE, allowed_hosts=["testserver"], users_file=tmp_path / "users.json",
                             roles_file=tmp_path / "roles.json", projects_file=tmp_path / "projects.json",
                             transport=httpx.MockTransport(lambda r: httpx.Response(404)))

    def client(email, project=None):
        c = TestClient(application)
        assert c.post("/api/auth/login", json={"email": email, "password": PW}).status_code == 200
        if project:
            c.headers["X-Project"] = project
        return c
    return client, application


REPLY = {"question": "Is IVF painful?", "platform": "quora", "source_url": "https://www.quora.com/q/1"}


def test_every_api_route_has_a_permission_rule(app):
    _, application = app
    missing = []
    for route in application.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/") or path in _PUBLIC_API:
            continue
        concrete = re.sub(r"\{[^}]+\}", "x1", path)
        for method in route.methods - {"HEAD", "OPTIONS"}:
            if rbac.required(method, concrete) is None:
                missing.append(f"{method} {path}")
    assert not missing, f"routes without a permission rule: {missing}"


def test_built_in_roles_do_what_they_say(app):
    client, _ = app
    mk, rv, vw = client("mk@x.com"), client("rv@x.com"), client("vw@x.com", "abha-surgy")
    item = mk.post("/api/replies", json={**REPLY, "reply": "Most people feel mild discomfort."})
    assert item.status_code == 200, item.text
    rid = item.json()["id"]
    assert mk.post(f"/api/replies/{rid}/approve", json={}).status_code == 403  # marketers draft, reviewers approve
    assert mk.get("/api/users").status_code == 403
    assert mk.get("/api/searches").status_code == 200
    assert rv.post(f"/api/replies/{rid}/approve", json={}).status_code == 200
    assert rv.post("/api/replies", json=REPLY).status_code == 403  # reviewers don't create
    assert vw.get("/api/searches").status_code == 200 and vw.post("/api/trends", json={"keywords": ["ivf"]}).status_code == 403
    me = mk.get("/api/auth/me").json()
    assert "CAMPAIGNS_REPLIES_CREATE" in me["permissions"] and "CAMPAIGNS_REPLIES_APPROVE" not in me["permissions"]


def test_no_one_hands_out_more_than_they_have(app):
    client, _ = app
    adm = client("adm@x.com")
    new = {"email": "n@x.com", "name": "New Person", "password": PW}
    assert adm.post("/api/users", json={**new, "roles": ["super_admin"]}).status_code == 403
    assert adm.post("/api/users", json={**new, "roles": ["marketer"], "projects": ["abha-surgy"]}).status_code == 200
    assert adm.post("/api/users", json={**new, "email": "m@x.com", "roles": ["nope"]}).status_code == 400
    boss_id = next(u["id"] for u in adm.get("/api/users").json()["items"] if u["email"] == "boss@x.com")
    assert adm.patch(f"/api/users/{boss_id}", json={"active": False}).status_code == 403
    assert adm.post("/api/roles", json={"name": "Agency", "permissions": ["RESEARCH_KEYWORDS_VIEW"]}).status_code == 403  # no USERS_ROLES_CREATE


def test_roles_can_be_created_edited_and_protected(app):
    client, _ = app
    boss = client("boss@x.com")
    catalog = boss.get("/api/rbac").json()
    ids = {pa["tag"]: pa["id"] for page in catalog["pages"] for pa in page["page_actions"]}
    assert {p["module"] for p in catalog["pages"]} == {"RESEARCH", "CAMPAIGNS", "OPTIMIZATION", "USERS"}
    assert "USERS_ROLES_ASSIGN_PERMISSION" in ids  # marketing-agent tag format: PAGE_CODE + _ + ACTION
    by_name = {r["name"]: r for r in catalog["roles"]}
    role = boss.post("/api/roles", json={"name": "Agency writer", "description": "Outside writers", "type": "MARKETER"})
    assert role.status_code == 200, role.text
    rid = role.json()["id"]
    granted = [ids["RESEARCH_KEYWORDS_VIEW"], ids["CAMPAIGNS_REPLIES_VIEW"], ids["CAMPAIGNS_REPLIES_CREATE"]]
    saved = boss.put(f"/api/roles/{rid}/permissions", json={"page_action_ids": granted})
    assert saved.status_code == 200 and set(saved.json()["permissions"]) == {"RESEARCH_KEYWORDS_VIEW", "CAMPAIGNS_REPLIES_VIEW", "CAMPAIGNS_REPLIES_CREATE"}
    assert boss.get(f"/api/roles/{rid}/permissions").json()["granted"] == sorted(granted)
    assert boss.patch(f"/api/roles/{rid}", json={"status": False}).json()["status"] is False
    sa = by_name["Super Admin"]["id"]
    assert boss.put(f"/api/roles/{sa}/permissions", json={"page_action_ids": []}).status_code == 400
    assert boss.patch(f"/api/roles/{sa}", json={"status": False}).status_code == 400  # the only Super Admin role
    assert boss.delete(f"/api/roles/{by_name['Admin']['id']}").status_code == 400  # built-in
    assert boss.post("/api/roles", json={"name": "Agency writer"}).status_code == 400  # duplicate name
    assert boss.put(f"/api/roles/{rid}/permissions", json={"page_action_ids": [99999]}).status_code == 400
    assert boss.delete(f"/api/roles/{rid}").status_code == 204
    assert boss.get("/api/roles/abc/permissions").status_code == 404


def test_admins_cannot_grant_what_they_lack(app):
    client, _ = app
    boss, adm = client("boss@x.com"), client("adm@x.com")
    rid = boss.post("/api/roles", json={"name": "Helpers"}).json()["id"]
    ids = {pa["tag"]: pa["id"] for page in boss.get("/api/rbac").json()["pages"] for pa in page["page_actions"]}
    assert adm.put(f"/api/roles/{rid}/permissions", json={"page_action_ids": [ids["USERS_ROLES_DELETE"]]}).status_code == 403


def test_projects_keep_their_data_and_brand_apart(app):
    client, _ = app
    boss_indira, boss_abha = client("boss@x.com", "indira-ivf"), client("boss@x.com", "abha-surgy")
    r = boss_indira.post("/api/replies", json={**REPLY, "reply": "Mild discomfort is common."}).json()
    assert "Indira IVF" in r["reply"]  # signed with the project's brand
    assert len(boss_indira.get("/api/replies").json()["items"]) == 1
    assert boss_abha.get("/api/replies").json()["items"] == []  # another project can't see it
    assert boss_abha.post(f"/api/replies/{r['id']}/approve", json={}).status_code == 404  # other project's reply
    assert boss_abha.delete(f"/api/replies/{r['id']}").status_code == 404
    a = boss_abha.post("/api/replies", json={**REPLY, "reply": "Mild discomfort is common."}).json()
    assert "Abha Surgy Centre" in a["reply"]
    assert boss_abha.get("/api/replies").json()["brand_name"] == "Abha Surgy Centre"


def test_project_access_and_switcher(app):
    client, _ = app
    mk = client("mk@x.com")  # only Indira IVF
    me = mk.get("/api/auth/me").json()
    assert [p["id"] for p in me["projects"]] == ["indira-ivf"] and me["project"] == "indira-ivf"
    mk.headers["X-Project"] = "abha-surgy"
    assert mk.get("/api/replies").status_code == 403
    vw = client("vw@x.com")  # only Abha: lands there without choosing
    assert vw.get("/api/auth/me").json()["project"] == "abha-surgy"


def test_projects_admin(app):
    client, _ = app
    boss = client("boss@x.com")
    created = boss.post("/api/projects", json={"name": "Matcare", "brand_name": "Matcare Hospital",
                                               "website": "https://www.matcare.example", "own_brand_terms": "matcare, mat care"})
    assert created.status_code == 200, created.text
    pid = created.json()["id"]
    assert created.json()["own_brand_terms"] == ["matcare", "mat care"]
    upd = boss.patch(f"/api/projects/{pid}", json={"meta_page_access_token": "EAAB" + "x" * 40})
    assert upd.json()["meta_page_access_token_set"] is True and "meta_page_access_token" not in upd.json()
    assert boss.patch(f"/api/projects/{pid}", json={"website": "matcare.example"}).status_code == 400
    assert boss.delete("/api/projects/indira-ivf").status_code == 400  # default project stays
    boss.headers["X-Project"] = pid
    boss.post("/api/replies", json=REPLY)
    assert boss.delete(f"/api/projects/{pid}").status_code == 400  # still has data
    assert client("mk@x.com").post("/api/projects", json={"name": "X Y"}).status_code == 403


def test_other_projects_never_use_the_default_projects_accounts():
    store = ProjectStore()
    indira = project_settings(BASE, store.get("indira-ivf"), None)
    abha = project_settings(BASE, store.get("abha-surgy"), None)
    assert indira.meta_page_access_token == BASE.meta_page_access_token and indira.reddit_username == "indira_official"
    assert abha.meta_page_access_token is None and abha.reddit_username is None and abha.youtube_oauth_refresh_token is None
    assert abha.brand_name == "Abha Surgy Centre" and abha.own_brand_terms == ("abha",)


def test_accounts_from_before_roles_are_upgraded():
    assert upgrade({"id": "1", "role": "admin"})["roles"] == ["super_admin"]
    old = upgrade({"id": "2", "role": "member"})
    assert old["roles"] == ["marketer"] and old["projects"] == ["*"] and "role" not in old



def test_super_admin_always_has_every_project(tmp_path):
    from seo_connect.accounts import ALL_PROJECTS, UserStore, can_open
    from seo_connect.rbac import RbacStore

    rbac = RbacStore()
    users = UserStore(tmp_path / "users.json", rbac=rbac)
    boss = users.create(email="boss@example.com", name="Boss", password="Passw0rd!x", roles=[1], projects=["abha-surgy"])
    assert boss["projects"] == [ALL_PROJECTS] and can_open(boss, "indira-ivf")
    users.update(boss["id"], projects=["abha-surgy"], acting_id=boss["id"])
    assert users.get(boss["id"])["projects"] == [ALL_PROJECTS]
    marketer = users.create(email="m@example.com", name="Mark", password="Passw0rd!x", roles=["marketer"], projects=["abha-surgy"])
    assert can_open(marketer, "abha-surgy") and not can_open(marketer, "indira-ivf")
    users.update(marketer["id"], roles=[1], acting_id=boss["id"])  # promoted: every project
    assert users.get(marketer["id"])["projects"] == [ALL_PROJECTS]
