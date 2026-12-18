"""Execution trace of agent runs and AI jobs: the real tool calls, LLM calls, validations and AWS applies, in order.
Spans are buffered in memory (worker threads only append) and written by the owner thread on flush()."""
from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from ..models.ai import TraceSpan

MAX_SPANS = 20_000
RETENTION_DAYS = 30
_STR = 2500
_LIST = 40


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def clip(obj, depth: int = 0):
    """Bound the size of what a span stores (prompts, tag sets, evidence)."""
    if isinstance(obj, str):
        return obj if len(obj) <= _STR else obj[:_STR] + "…"
    if depth > 5:
        return None
    if isinstance(obj, dict):
        return {str(k)[:120]: clip(v, depth + 1) for k, v in list(obj.items())[:_LIST]}
    if isinstance(obj, (list, tuple)):
        return [clip(v, depth + 1) for v in list(obj)[:_LIST]]
    return obj


class Tracer:
    def __init__(self, *, job_id: str | None = None, agent_run_id: str | None = None):
        self.job_id, self.agent_run_id = job_id, agent_run_id
        self._pending: list[dict] = []
        self._lock = threading.Lock()
        self._seq = 0
        self._batch = 0
        self.dropped = 0

    def next_batch(self) -> int:
        with self._lock:
            self._batch += 1
            return self._batch

    def add(self, phase: str, tool: str, *, status: str = "ok", resource_id: str | None = None, batch: int | None = None,
            at: datetime | None = None, duration_ms: int | None = None, tokens_in: int = 0, tokens_out: int = 0,
            **data) -> None:
        with self._lock:
            if self._seq >= MAX_SPANS:
                self.dropped += 1
                return
            self._seq += 1
            self._pending.append({
                "seq": self._seq, "phase": phase, "name": tool[:128], "status": status, "resource_id": resource_id,
                "batch": batch, "started_at": at or utcnow(), "duration_ms": duration_ms, "tokens_in": tokens_in,
                "tokens_out": tokens_out, "data_json": json.dumps(clip(data), ensure_ascii=False, default=str),
            })

    @contextmanager
    def span(self, phase: str, tool: str, **kw):
        """Times a block; the block fills rec["status"] / rec["data"] / rec["tokens_in"|"tokens_out"]."""
        rec: dict = {"status": "ok", "data": {}}
        at, t0 = utcnow(), time.perf_counter()
        try:
            yield rec
        except Exception as e:
            rec["status"] = "failed"
            rec["data"]["error"] = f"{type(e).__name__}: {e}"[:500]
            raise
        finally:
            self.add(phase, tool, status=rec["status"], at=at, duration_ms=round((time.perf_counter() - t0) * 1000),
                     tokens_in=rec.get("tokens_in", 0), tokens_out=rec.get("tokens_out", 0), **kw, **rec["data"])

    def flush(self, db: Session) -> None:
        with self._lock:
            rows, self._pending = self._pending, []
        if not rows:
            return
        db.bulk_insert_mappings(TraceSpan, [r | {"job_id": self.job_id, "agent_run_id": self.agent_run_id} for r in rows])
        db.commit()


def purge(db: Session, days: int = RETENTION_DAYS) -> None:
    db.query(TraceSpan).filter(TraceSpan.started_at < utcnow() - timedelta(days=days)).delete(synchronize_session=False)
    db.commit()


def ms_since(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)
