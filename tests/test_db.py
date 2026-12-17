"""Storage on database tables.

Offline: every store runs on an in-memory stand-in for seo_connect.db.Table.
Live (opt-in): set SEO_CONNECT_TEST_DB=1 to run the real Table against the .env database, inside a throwaway
schema that is dropped afterwards (the shared UAT server is never touched otherwise).
"""

import json
import os
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from seo_connect.accounts import UserStore
from seo_connect.answer_writer import AiAnswers
from seo_connect.config import Settings
from seo_connect.manual_answers import ManualAnswers
from seo_connect.replies import ReplyQueue
from seo_connect.store import SearchStore
from seo_connect.youtube_account import YouTubeAccount


class FakeTable:
    """Same interface as seo_connect.db.Table, kept in memory; counts writes so sync() diffing is checked."""

    def __init__(self):
        self.rows, self.meta, self.order, self.writes, self._v = {}, {}, [], 0, 0

    def load(self):
        return json.loads(json.dumps(self.rows))

    def sync(self, items, meta=None):
        for k, v in items.items():
            if self.rows.get(k) != v:
                self.rows[k] = json.loads(json.dumps(v)); self.writes += 1; self._v += 1
                if k not in self.order:
                    self.order.insert(0, k)
        for k in [k for k in self.rows if k not in items]:
            del self.rows[k]; self.order.remove(k); self.writes += 1; self._v += 1

    def version(self):
        return len(self.rows), self._v

    def get(self, i):
        return self.rows.get(i)

    def get_fresh(self, i, age):
        return self.rows.get(i)

    def put(self, i, data, meta=None):
        self.rows[i], self.meta[i] = data, meta
        if i not in self.order:
            self.order.insert(0, i)
        self.writes += 1; self._v += 1

    def delete(self, i):
        found = self.rows.pop(i, None) is not None
        if found:
            self.order.remove(i)
        return found

    def delete_many(self, ids):
        for i in ids:
            self.delete(i)

    def list_meta(self, limit=500):
        return [(i, self.meta.get(i)) for i in self.order[:limit]]


def test_users_on_a_table_and_another_process_sees_them():
    table = FakeTable()
    store = UserStore(table=table)
    store.create(email="a@example.com", name="Asha A", password="Passw0rd!", role="admin")
    assert table.writes == 1  # only the new row
    other = UserStore(table=table)  # e.g. scripts/create_user.py
    other.create(email="b@example.com", name="Bina B", password="Passw0rd!")
    store._checked_at = 0  # skip the 2-second wait
    assert store.by_email("b@example.com") is not None
    assert store.authenticate("a@example.com", "Passw0rd!") is not None


def test_searches_replies_answers_youtube_on_tables():
    searches = SearchStore(table=FakeTable(), keep=2)
    ids = [searches.save({"keyword": f"k{i}", "total_keywords": i}) for i in range(3)]
    assert [s["keyword"] for s in searches.list()] == ["k2", "k1"]  # keep=2: oldest removed
    assert searches.get(ids[0]) is None and searches.get(ids[2])["keyword"] == "k2"
    assert searches.delete(ids[2]) and searches.get(ids[2]) is None
    reopened = SearchStore(table=searches.table, keep=2)
    assert [s["keyword"] for s in reopened.list()] == ["k1"]
    # the cap is per project: another project's searches don't push these out
    searches.save({"keyword": "abha", "project_id": "abha-surgy"})
    searches.save({"keyword": "abha2", "project_id": "abha-surgy"})
    searches.save({"keyword": "abha3", "project_id": "abha-surgy"})
    assert [s["keyword"] for s in searches.list() if s.get("project_id") is None] == ["k1"]
    assert [s["keyword"] for s in searches.list() if s.get("project_id") == "abha-surgy"] == ["abha3", "abha2"]

    rt = FakeTable()
    q = ReplyQueue(Settings(brand_name="Indira IVF"), table=rt)
    item = q.add(question="Is IVF painful?", platform="quora", record_type="question",
                 source_url="https://www.quora.com/q/1", graph_id=None, context=[], reply=None)
    assert ReplyQueue(Settings(), table=rt).get(item["id"])["question"] == "Is IVF painful?"

    at = FakeTable()
    AiAnswers(table=at).put_many({"k1": {"answer": "x", "created_at": "2026"}}, {"k1": "q?"})
    assert AiAnswers(table=at).get("k1")["question"] == "q?"

    mt = FakeTable()
    m = ManualAnswers(table=mt)
    m.set("https://www.quora.com/q/1", "Q?", ["An answer"])
    assert ManualAnswers(table=mt).all()

    st = FakeTable()
    YouTubeAccount(table=st).save("refresh-token", "a@example.com")
    assert YouTubeAccount(table=st).refresh_token == "refresh-token"
    YouTubeAccount(table=st).clear()
    assert YouTubeAccount(table=st).refresh_token is None and st.rows == {}


def test_server_uses_the_tables(tmp_path):
    import server
    from seo_connect import db as database

    class FakeDb:
        def __init__(self):
            self.tables = {name: FakeTable() for name in database.TABLES}

        def table(self, name):
            return self.tables[name]

    fake = FakeDb()
    app = server.create_app(Settings(), require_login=False, allowed_hosts=["testserver"], db=fake,
                            transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    client = TestClient(app)
    res = client.post("/api/replies", json={"question": "Q?", "platform": "quora", "source_url": "https://www.quora.com/q/2",
                                            "reply": "An answer naming the clinic."})
    assert res.status_code == 200, res.text
    assert res.json()["id"] in fake.tables["replies"].rows
    assert client.get("/api/audits").json() == {"items": []}


# ---------------------------------------------------------------------------------------------- live (opt-in)

@pytest.mark.skipif(os.environ.get("SEO_CONNECT_TEST_DB") != "1", reason="set SEO_CONNECT_TEST_DB=1 to test the real database")
def test_real_database_in_a_throwaway_schema():
    from seo_connect.db import Database

    s = Settings.from_env(Path(__file__).resolve().parent.parent / ".env")
    assert s.db_host, "DB_HOST must be set in .env"
    schema = f"test_{uuid.uuid4().hex[:8]}"
    db = Database(host=s.db_host, port=s.db_port, user=s.db_user, password=s.db_password, dbname=s.db_name,
                  ssl=s.db_ssl, schema=schema)
    try:
        db.ensure_schema()
        users = db.table("users")
        users.sync({"u1": {"id": "u1", "email": "A@x.com"}, "u2": {"id": "u2", "email": "b@x.com"}})
        assert set(db.table("users").load()) == {"u1", "u2"}
        users.sync({"u1": {"id": "u1", "email": "A@x.com"}})  # u2 removed, u1 unchanged
        assert set(db.table("users").load()) == {"u1"}
        with pytest.raises(Exception):  # unique email, case-insensitive
            db.table("users").put("u3", {"id": "u3", "email": "a@X.com"})
        audits = db.table("audits")
        audits.put("a1", {"site": "x", "big": list(range(1000))}, {"site": "x"})
        assert audits.get("a1")["big"][-1] == 999 and audits.list_meta() == [("a1", {"site": "x"})]
        assert audits.delete("a1") and audits.get("a1") is None
        cache = db.table("cache")
        cache.put("trends:k", {"v": 1})
        assert cache.get_fresh("trends:k", 60) == {"v": 1}
        db.run("update cache set updated_at = now() - interval '2 hours' where id = 'trends:k'")
        assert cache.get_fresh("trends:k", 60) is None  # expired
        count, latest = users.version()
        assert count == 1 and latest is not None
    finally:
        db.run(f'drop schema if exists "{schema}" cascade')
        db.close()


def test_manual_answers_stay_in_their_project(tmp_path):
    from seo_connect.manual_answers import ManualAnswers, in_scope, scoped
    assert scoped("", "k") == "k" and scoped("abha-surgy", "k") == "abha-surgy::k"
    assert in_scope("", "k") == "k" and in_scope("", "abha-surgy::k") is None
    assert in_scope("abha-surgy", "abha-surgy::k") == "k" and in_scope("abha-surgy", "k") is None
    store = ManualAnswers(tmp_path / "answers.json")
    store.set("https://x.com/q", "Is IVF painful?", ["Mild discomfort."])  # default project
    store.set("https://x.com/q", "Is IVF painful?", ["Abha's answer."], scope="abha-surgy")
    assert [a["text"] for v in store.all().values() for a in v["answers"]] == ["Mild discomfort."]
    assert [a["text"] for v in store.all("abha-surgy").values() for a in v["answers"]] == ["Abha's answer."]
    assert store.all("matecare") == {}
