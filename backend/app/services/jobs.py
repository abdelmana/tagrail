"""DB-tracked background jobs (bulk proposal generation / application)."""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models.remediation import Job

log = logging.getLogger(__name__)

Progress = Callable[..., None]  # progress(done, message="", live: dict | None = None)
JobFn = Callable[[Session, Progress, threading.Event], dict]

_CANCEL: dict[str, threading.Event] = {}


def job_to_dict(j: Job) -> dict:
    return {
        "id": j.id, "kind": j.kind, "status": j.status, "progress": j.progress, "total": j.total,
        "message": j.message, "result": json.loads(j.result_json or "{}"), "created_by": j.created_by,
        "created_at": j.created_at.isoformat() if j.created_at else None,
        "finished_at": j.finished_at.isoformat() if j.finished_at else None,
        "cancelling": j.status == "running" and j.id in _CANCEL and _CANCEL[j.id].is_set(),
    }


def cancel(job_id: str) -> bool:
    ev = _CANCEL.get(job_id)
    if ev is None:
        return False
    ev.set()
    return True


def start_job(db: Session, kind: str, total: int, actor: str, fn: JobFn, job_id: str | None = None) -> Job:
    """job_id: chosen by the caller when `fn` needs it (e.g. to link what it writes to the job)."""
    job = Job(id=job_id or str(uuid.uuid4()), kind=kind, total=total, created_by=actor)
    db.add(job)
    db.commit()
    _CANCEL[job.id] = threading.Event()
    threading.Thread(target=_run, args=(job.id, fn), name=f"job-{job.id[:8]}", daemon=True).start()
    return job


def _run(job_id: str, fn: JobFn) -> None:
    db = SessionLocal()
    try:
        def progress(done: int, message: str = "", live: dict | None = None) -> None:
            values = {"progress": done, "message": message[:500]}
            if live is not None:
                values["result_json"] = json.dumps(live, default=str)
            db.query(Job).filter(Job.id == job_id).update(values)
            db.commit()

        result = fn(db, progress, _CANCEL.get(job_id) or threading.Event())
        db.query(Job).filter(Job.id == job_id).update({
            "status": "success", "result_json": json.dumps(result, default=str),
            "finished_at": datetime.now(timezone.utc),
        })
        db.commit()
    except Exception as e:  # noqa: BLE001
        log.exception("Job %s failed", job_id)
        db.rollback()
        db.query(Job).filter(Job.id == job_id).update({
            "status": "failed", "message": str(e)[:500], "finished_at": datetime.now(timezone.utc),
        })
        db.commit()
    finally:
        _CANCEL.pop(job_id, None)
        db.close()
