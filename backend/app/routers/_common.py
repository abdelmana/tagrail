"""Shared helpers for routers."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_or_404(db: Session, model, obj_id: str, label: str = "Object"):
    obj = db.get(model, obj_id)
    if obj is None:
        raise HTTPException(status_code=404, detail=f"{label} not found.")
    return obj


_WINDOWS: dict[str, deque] = defaultdict(deque)
_WINDOWS_LOCK = threading.Lock()


def rate_limited(key: str, limit: int, window: float = 60) -> bool:
    """Sliding-window limiter (in memory, per process): True when `key` already used its `limit` calls in `window` s."""
    now = time.monotonic()
    with _WINDOWS_LOCK:
        q = _WINDOWS[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False
