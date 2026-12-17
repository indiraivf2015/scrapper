"""Long actions as background jobs: poll, finish, and Cancel that really stops the server work (offline)."""

import asyncio
import time

import httpx
from fastapi.testclient import TestClient

from seo_connect.config import Settings
from server import create_app

PAGE = "<html><head><title>Clinic</title></head><body><h1>IVF</h1><p>" + "text " * 300 + "</p></body></html>"


def slow_site(request: httpx.Request) -> httpx.Response:
    if request.url.path in ("/robots.txt", "/sitemap.xml", "/llms.txt"):
        return httpx.Response(404)
    return httpx.Response(200, html=PAGE, headers={"content-type": "text/html"})


def make(tmp_path, transport):
    app = create_app(Settings(), require_login=False, audits_dir=tmp_path / "audits", transport=transport,
                     audit_resolve=lambda host: ["93.184.216.34"])
    return app


def poll(client, job_id, until=("done", "failed", "cancelled"), timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in until:
            return job
        time.sleep(0.2)
    raise AssertionError(f"job still {job['status']}")


def test_audit_runs_as_a_job_and_returns_the_result(tmp_path):
    with TestClient(make(tmp_path, httpx.MockTransport(slow_site))) as c:
        started = c.post("/api/audit?job=1", json={"url": "https://clinic.example", "max_pages": 2})
        assert started.status_code == 202 and started.json()["status"] == "running"
        job = poll(c, started.json()["id"])
        assert job["status"] == "done", job
        assert job["result"]["id"] and c.get("/api/audits").json()["items"][0]["id"] == job["result"]["id"]


def test_cancel_stops_the_job_and_saves_nothing(tmp_path):
    async def hanging(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return slow_site(request)

    with TestClient(make(tmp_path, httpx.MockTransport(hanging))) as c:
        jid = c.post("/api/audit?job=1", json={"url": "https://clinic.example", "max_pages": 2}).json()["id"]
        assert c.delete(f"/api/jobs/{jid}").json()["status"] == "cancelled"
        assert poll(c, jid)["status"] == "cancelled"
        time.sleep(0.3)
        assert c.get("/api/audits").json()["items"] == []
        assert c.get("/api/jobs/ffffffffffffffff").status_code == 404


def test_plain_requests_still_answer_directly(tmp_path):
    with TestClient(make(tmp_path, httpx.MockTransport(slow_site))) as c:
        res = c.post("/api/audit", json={"url": "https://clinic.example", "max_pages": 2})
        assert res.status_code == 200 and res.json()["id"]
