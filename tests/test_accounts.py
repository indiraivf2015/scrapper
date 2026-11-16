"""Sign-in, sessions and account management (offline)."""

import httpx
import pytest
from fastapi.testclient import TestClient

from seo_connect.accounts import AccountError, UserStore, check_password
from seo_connect.config import Settings
from server import SESSION_COOKIE, create_app

ADMIN = {"email": "admin@example.com", "password": "Admin-pass-1"}
MEMBER = {"email": "member@example.com", "password": "Member-pass-1"}


@pytest.fixture
def setup(tmp_path):
    users_file = tmp_path / "users.json"
    store = UserStore(users_file)
    store.create(email=ADMIN["email"], name="Asha Admin", password=ADMIN["password"], role="admin")
    store.create(email=MEMBER["email"], name="Meera Member", password=MEMBER["password"])

    app = create_app(Settings(brand_name="Indira IVF"), allowed_hosts=["testserver"], users_file=users_file,
                     transport=httpx.MockTransport(lambda r: httpx.Response(404)))

    def client():  # each call is another browser against the same server
        return TestClient(app)
    return client, users_file


def signed_in(client, who):
    res = client.post("/api/auth/login", json=who)
    assert res.status_code == 200, res.text
    return res.json()["user"]


def test_api_needs_sign_in_but_page_does_not(setup):
    client = setup[0]()
    assert client.get("/api/searches").status_code == 401
    assert client.get("/api/replies").status_code == 401
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["user"] is None


def test_login_sets_http_only_cookie_and_logout_ends_session(setup):
    client = setup[0]()
    res = client.post("/api/auth/login", json={**ADMIN, "email": "  ADMIN@example.com "})
    assert res.status_code == 200
    cookie = res.headers["set-cookie"]
    assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()
    assert "password_hash" not in res.text
    assert client.get("/api/auth/me").json()["user"]["email"] == ADMIN["email"]
    assert client.get("/api/searches").status_code == 200

    token = client.cookies.get(SESSION_COOKIE)
    assert client.post("/api/auth/logout").status_code == 204
    client.cookies.set(SESSION_COOKIE, token)  # a stolen copy of the old cookie is useless
    assert client.get("/api/searches").status_code == 401


def test_wrong_password_and_lockout(setup):
    client = setup[0]()
    for _ in range(5):
        assert client.post("/api/auth/login", json={**MEMBER, "password": "nope-nope-1"}).status_code == 401
    assert client.post("/api/auth/login", json=MEMBER).status_code == 429  # locked even with the right one
    assert client.post("/api/auth/login", json=ADMIN).status_code == 200  # other accounts unaffected


def test_cross_origin_login_refused(setup):
    client = setup[0]()
    res = client.post("/api/auth/login", json=ADMIN, headers={"Origin": "https://evil.example"})
    assert res.status_code == 403


def test_no_accounts_yet_explains_how_to_create_one(tmp_path):
    client = TestClient(create_app(Settings(), allowed_hosts=["testserver"], users_file=tmp_path / "u.json"))
    res = client.post("/api/auth/login", json=ADMIN)
    assert res.status_code == 409 and "create_user.py" in res.json()["detail"]


def test_members_cannot_manage_accounts(setup):
    client = setup[0]()
    signed_in(client, MEMBER)
    assert client.get("/api/users").status_code == 403
    assert client.post("/api/users", json={"email": "x@example.com", "name": "X Y", "password": "Abcdefg-1"}).status_code == 403


def test_admin_adds_edits_resets_and_deletes_accounts(setup):
    client = setup[0]()
    signed_in(client, ADMIN)
    created = client.post("/api/users", json={"email": "New@Example.com", "name": "Nisha New", "roles": ["marketer"],
                                              "password": "Welcome-2026"})
    assert created.status_code == 200, created.text
    user = created.json()
    assert user["email"] == "new@example.com" and "password_hash" not in user
    assert client.post("/api/users", json={"email": "new@example.com", "name": "Dup", "password": "Welcome-2026"}).status_code == 400
    assert client.post("/api/users", json={"email": "weak@example.com", "name": "Weak", "password": "short"}).status_code == 400

    other = setup[0]()
    signed_in(other, {"email": "new@example.com", "password": "Welcome-2026"})
    assert client.patch(f"/api/users/{user['id']}", json={"active": False}).json()["active"] is False
    assert other.get("/api/searches").status_code == 401  # disabling signs them out at once
    assert other.post("/api/auth/login", json={"email": "new@example.com", "password": "Welcome-2026"}).status_code == 401

    client.patch(f"/api/users/{user['id']}", json={"active": True})
    assert client.post(f"/api/users/{user['id']}/password", json={"password": "Reset-pass-9"}).status_code == 204
    signed_in(other, {"email": "new@example.com", "password": "Reset-pass-9"})
    assert client.delete(f"/api/users/{user['id']}").status_code == 204
    assert other.get("/api/searches").status_code == 401
    assert len(client.get("/api/users").json()["items"]) == 2


def test_admin_cannot_lock_themselves_out(setup):
    client = setup[0]()
    me = signed_in(client, ADMIN)
    assert client.patch(f"/api/users/{me['id']}", json={"roles": ["marketer"]}).status_code == 400
    assert client.patch(f"/api/users/{me['id']}", json={"active": False}).status_code == 400
    assert client.delete(f"/api/users/{me['id']}").status_code == 400


def test_last_admin_rule(tmp_path):
    store = UserStore(tmp_path / "u.json")
    a = store.create(email="a@example.com", name="A One", password="Passw0rd!", role="admin")
    b = store.create(email="b@example.com", name="B Two", password="Passw0rd!", role="admin")
    store.update(b["id"], acting_id=a["id"], role="member")
    with pytest.raises(AccountError):
        store.delete(a["id"], acting_id=b["id"])  # would leave no admin


def test_change_own_password_and_profile(setup):
    client = setup[0]()
    signed_in(client, MEMBER)
    elsewhere = setup[0]()
    signed_in(elsewhere, MEMBER)
    bad = client.post("/api/auth/password", json={"current_password": "wrong-1", "new_password": "Brand-new-1"})
    assert bad.status_code == 400
    assert client.post("/api/auth/password", json={"current_password": MEMBER["password"],
                                                   "new_password": "Brand-new-1"}).status_code == 204
    assert client.get("/api/searches").status_code == 200  # this browser stays signed in
    assert elsewhere.get("/api/searches").status_code == 401  # other browsers are signed out
    assert client.put("/api/auth/me", json={"name": "Meera M."}).json()["user"]["name"] == "Meera M."


def test_passwords_are_hashed_on_disk(setup):
    _, users_file = setup
    text = users_file.read_text(encoding="utf-8")
    assert ADMIN["password"] not in text and "scrypt$" in text
    stored = UserStore(users_file).by_email(ADMIN["email"])
    assert check_password(ADMIN["password"], stored["password_hash"])
    assert not check_password("Admin-pass-2", stored["password_hash"])


def test_reply_approval_records_the_signed_in_account(setup):
    admin = setup[0]()
    signed_in(admin, ADMIN)
    member_id = next(u["id"] for u in admin.get("/api/users").json()["items"] if u["email"] == MEMBER["email"])
    assert admin.patch(f"/api/users/{member_id}", json={"roles": ["marketer", "reviewer"]}).status_code == 200
    client = setup[0]()
    signed_in(client, MEMBER)
    item = client.post("/api/replies", json={
        "question": "Is IVF painful?", "platform": "quora", "source_url": "https://www.quora.com/q/1",
        "reply": "Most people feel mild discomfort. Speak to a fertility specialist about your case.",
    })
    assert item.status_code == 200, item.text
    res = client.post(f"/api/replies/{item.json()['id']}/approve", json={"approver": "Somebody Else"})
    assert res.status_code == 200, res.text
    assert "Meera Member" in str(res.json()) and "Somebody Else" not in str(res.json())


def test_account_created_by_the_script_works_without_restart(tmp_path):
    users_file = tmp_path / "users.json"
    client = TestClient(create_app(Settings(), allowed_hosts=["testserver"], users_file=users_file))
    assert client.post("/api/auth/login", json=ADMIN).status_code == 409  # no accounts yet
    UserStore(users_file).create(email=ADMIN["email"], name="Asha Admin", password=ADMIN["password"], role="admin")
    assert client.post("/api/auth/login", json=ADMIN).status_code == 200


def test_first_admin_setup_only_on_the_server_machine(tmp_path):
    app = create_app(Settings(), allowed_hosts=["testserver"], users_file=tmp_path / "users.json")
    body = {"name": "Asha Admin", "email": "asha@example.com", "password": "Admin-pass-1"}

    remote = TestClient(app)  # client host "testclient": another computer
    assert remote.get("/api/auth/me").json()["setup_here"] is False
    assert remote.post("/api/auth/setup", json=body).status_code == 403

    local = TestClient(app, client=("127.0.0.1", 50000))
    proxied = local.post("/api/auth/setup", json=body, headers={"X-Forwarded-For": "203.0.113.9"})
    assert proxied.status_code == 403  # through nginx it is not "on the server"
    assert local.get("/api/auth/me").json()["setup_here"] is True
    assert local.post("/api/auth/setup", json={**body, "password": "short"}).status_code == 400

    res = local.post("/api/auth/setup", json={**body, "roles": ["marketer"]})  # roles are ignored: always Super Admin
    assert res.status_code == 200, res.text
    assert res.json()["user"]["is_super_admin"] is True
    assert local.get("/api/searches").status_code == 200  # signed in straight away
    assert local.get("/api/auth/me").json()["setup_needed"] is False
    assert local.post("/api/auth/setup", json={**body, "email": "x@example.com"}).status_code == 409  # only once
