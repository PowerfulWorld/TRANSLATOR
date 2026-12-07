"""Background job registry.

Translating a 19-page document takes minutes - far longer than any sensible
HTTP timeout - so document requests return a job id immediately and the client
polls for progress.  One worker thread per job; the model itself serialises
inside the backend.
"""
from __future__ import annotations

import logging
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("server.jobs")

PENDING, RUNNING, DONE, FAILED, CANCELLED = "pending", "running", "done", "failed", "cancelled"


@dataclass
class Job:
    id: str
    kind: str
    state: str = PENDING
    progress: float = 0.0
    stage: str = ""
    message: str = ""
    result: Any = None
    created: float = field(default_factory=time.time)
    started: float = 0.0
    finished: float = 0.0
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        self._cancel.set()

    def as_dict(self) -> dict:
        elapsed = (self.finished or time.time()) - (self.started or self.created)
        return {
            "id": self.id, "kind": self.kind, "state": self.state,
            "progress": round(self.progress, 4), "stage": self.stage,
            "message": self.message, "result": self.result,
            "elapsed": round(elapsed, 1),
        }


class JobRegistry:
    def __init__(self, keep: int = 50):
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._keep = keep

    def submit(self, kind: str, work: Callable[[Job], Any]) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind)
        with self._lock:
            self._jobs[job.id] = job
            self._prune()

        def runner() -> None:
            job.state = RUNNING
            job.started = time.time()
            try:
                job.result = work(job)
                job.state = CANCELLED if job.cancelled else DONE
                job.progress = 1.0
            except Exception as exc:
                job.state = FAILED
                job.message = f"{type(exc).__name__}: {exc}"
                log.error("job %s failed: %s", job.id, job.message)
                log.debug("%s", traceback.format_exc())
            finally:
                job.finished = time.time()

        threading.Thread(target=runner, name=f"job-{job.id}", daemon=True).start()
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def all(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created, reverse=True)

    def _prune(self) -> None:
        if len(self._jobs) <= self._keep:
            return
        finished = [j for j in self._jobs.values() if j.state in (DONE, FAILED, CANCELLED)]
        finished.sort(key=lambda j: j.finished or j.created)
        for job in finished[: len(self._jobs) - self._keep]:
            self._jobs.pop(job.id, None)


registry = JobRegistry()
