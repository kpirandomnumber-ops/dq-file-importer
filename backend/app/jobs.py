"""Einfache Hintergrund-Jobs (Thread-Pool) mit Fortschritt.

Für den Serverbetrieb mit mehreren Instanzen kann dieser Manager später gegen eine
Queue (z. B. Redis/RQ, Celery) getauscht werden; die API bleibt gleich.
"""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any, Callable


@dataclass
class Job:
    id: str
    kind: str
    dataset_id: str | None
    status: str = "queued"  # queued | running | done | failed
    progress: float | None = None  # 0..1, None = unbekannt
    message: str = ""
    result: Any = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class JobContext:
    def __init__(self, job: Job):
        self._job = job

    def progress(self, value: float | None, message: str | None = None) -> None:
        self._job.progress = None if value is None else max(0.0, min(1.0, value))
        if message is not None:
            self._job.message = message


class JobManager:
    def __init__(self, max_workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="dqi-job")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def submit(
        self, kind: str, fn: Callable[[JobContext], Any], dataset_id: str | None = None
    ) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, dataset_id=dataset_id)
        with self._lock:
            self._jobs[job.id] = job

        def run() -> None:
            job.status = "running"
            try:
                job.result = fn(JobContext(job))
                job.status = "done"
                job.progress = 1.0
            except Exception as exc:  # noqa: BLE001
                job.status = "failed"
                job.error = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()
            finally:
                job.finished_at = time.time()

        self._pool.submit(run)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def list(self, dataset_id: str | None = None) -> list[Job]:
        jobs = list(self._jobs.values())
        if dataset_id:
            jobs = [j for j in jobs if j.dataset_id == dataset_id]
        return sorted(jobs, key=lambda j: j.created_at, reverse=True)

    def wait(self, job_id: str, timeout: float = 60) -> Job:
        """Nur für Tests/CLI."""
        end = time.time() + timeout
        while time.time() < end:
            job = self._jobs[job_id]
            if job.status in ("done", "failed"):
                return job
            time.sleep(0.05)
        raise TimeoutError(job_id)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)
