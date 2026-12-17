"""Background jobs for the long actions (site audit, blog plan, campaign plan, social listening scan).

A long action used to run inside one HTTP request: behind nginx (60 s read timeout by default) a 3-minute plan
came back as a 504 while the server finished it anyway, and the browser's Cancel only closed the connection, so
the server kept spending API quota and still saved the result.

Now the browser starts the action with ?job=1 and gets a job id at once (202), polls GET /api/jobs/{id}, and
Cancel sends DELETE /api/jobs/{id}, which cancels the server task: nothing after the cancel runs, so nothing is
saved and no further API call is made. Jobs live in memory (a restart ends them) and are forgotten an hour after
they finish.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from typing import Any, Awaitable

from fastapi import HTTPException

KEEP_SECONDS = 3600
MAX_PER_USER = 4  # running jobs per account: a stuck tab can't flood the server


class JobError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


class Jobs:
    def __init__(self) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}

    def _prune(self) -> None:
        now = time.time()
        for jid in [j for j, job in self._jobs.items() if job.get("ended") and now - job["ended"] > KEEP_SECONDS]:
            self._jobs.pop(jid, None)

    def start(self, work: Awaitable[Any], *, kind: str, owner: str, project: str) -> dict[str, Any]:
        self._prune()
        running = sum(1 for j in self._jobs.values() if j["owner"] == owner and j["status"] in ("queued", "running"))
        if running >= MAX_PER_USER:
            if asyncio.iscoroutine(work):
                work.close()
            raise JobError(429, f"You already have {running} actions running. Wait for one to finish or cancel it.")
        jid = secrets.token_hex(8)
        job = {"id": jid, "kind": kind, "owner": owner, "project": project, "status": "running",
               "started": time.time(), "ended": None, "result": None, "error": None, "status_code": None}
        self._jobs[jid] = job

        async def run() -> None:
            try:
                job["result"] = await work
                job["status"] = "done"
            except asyncio.CancelledError:
                job["status"] = "cancelled"
            except HTTPException as exc:
                job.update(status="failed", status_code=exc.status_code,
                           error=exc.detail if isinstance(exc.detail, str) else "The request was refused.")
            except Exception:  # noqa: BLE001 - the server log has the trace; the user gets a plain message
                import logging
                logging.getLogger("jobs").exception("job %s (%s) failed", jid, kind)
                job.update(status="failed", status_code=500, error="This failed on the server. Try again later.")
            finally:
                job["ended"] = time.time()

        job["task"] = asyncio.get_running_loop().create_task(run())  # copies the request's project context
        return self.view(job)

    def _own(self, jid: str, owner: str) -> dict[str, Any]:
        job = self._jobs.get(jid)
        if job is None or job["owner"] != owner:
            raise JobError(404, "This action has finished long ago or doesn't exist.")
        return job

    def get(self, jid: str, owner: str) -> dict[str, Any]:
        return self.view(self._own(jid, owner), with_result=True)

    def cancel(self, jid: str, owner: str) -> dict[str, Any]:
        job = self._own(jid, owner)
        task = job.get("task")
        if task is not None and not task.done():
            task.cancel()
            job["status"] = "cancelled"
        return self.view(job)

    @staticmethod
    def view(job: dict[str, Any], with_result: bool = False) -> dict[str, Any]:
        out = {k: job[k] for k in ("id", "kind", "status", "error", "status_code")}
        out["seconds"] = round((job["ended"] or time.time()) - job["started"])
        if with_result and job["status"] == "done":
            out["result"] = job["result"]
        return out
