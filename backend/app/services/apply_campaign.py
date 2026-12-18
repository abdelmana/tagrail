"""Mass application of proposals on AWS with a live, UI-friendly progress payload (stored on the Job)."""
from __future__ import annotations

import threading
import time
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..ai.redact import scrub
from ..models.account import Account
from ..models.inventory import Resource
from ..models.remediation import Proposal
from . import remediation_service as rs
from .apply_errors import classify, is_connection

FLUSH_EVERY_S = 1.0
RECENT_MAX = 40


def run(db: Session, ids: list[str], actor: str, *, auto_approve: bool, max_parallel: int, progress,
        cancel: threading.Event, job_id: str | None = None) -> dict:
    """job_id: stored on every proposal this run applies (Campaigns view, rollback by job)."""
    accounts = {a.id: a.name for a in db.query(Account.id, Account.name)}
    meta: dict[str, dict] = {}
    for i in range(0, len(ids), 500):
        for pid, rid, name, rtype, acc in db.query(Proposal.id, Resource.id, Resource.name, Resource.resource_type,
                                                   Resource.account_id) \
                .join(Resource, Resource.id == Proposal.resource_id).filter(Proposal.id.in_(ids[i:i + 500])):
            meta[pid] = {"resource_id": rid, "name": name, "resource_type": rtype, "account_id": acc or ""}
    per_account: dict[str, dict] = {}
    for m in meta.values():
        a = per_account.setdefault(m["account_id"], {"id": m["account_id"], "name": accounts.get(m["account_id"], "?"),
                                                     "total": 0, "done": 0, "applied": 0, "failed": 0, "skipped": 0})
        a["total"] += 1
    t0 = time.monotonic()
    live = {"total": len(meta), "done": 0, "applied": 0, "failed": 0, "skipped": 0, "unreachable": 0,
            "started_at": datetime.now(timezone.utc), "aborted": [],
            "rate_per_min": 0.0, "eta_s": None, "accounts": per_account, "causes": {}, "recent": [], "cancelled": False}
    causes: dict[tuple, dict] = {}
    last_flush = 0.0

    def flush(force: bool = False) -> None:
        nonlocal last_flush
        now = time.monotonic()
        if not force and now - last_flush < FLUSH_EVERY_S:
            return
        last_flush = now
        elapsed = now - t0
        live["rate_per_min"] = round(60 * live["done"] / elapsed, 1) if elapsed > 1 else 0.0
        left = live["total"] - live["done"]
        live["eta_s"] = round(left * elapsed / live["done"]) if live["done"] and left else (0 if not left else None)
        live["causes"] = sorted(({**c, "types": dict(c["types"].most_common(6))} for c in causes.values()),
                                key=lambda c: -c["count"])
        live["cancelled"] = cancel.is_set()
        progress(live["done"], f"{live['applied']} applied, {live['failed']} failed", live)

    def on_result(pid: str, arn: str | None, err: str | None) -> None:
        m = meta.get(pid, {"resource_id": None, "name": "", "resource_type": "?", "account_id": ""})
        acc = per_account.get(m["account_id"]) or {}
        status = "applied" if err is None else "skipped" if err == rs.SKIPPED else \
            "unreachable" if is_connection(err) else "failed"
        if status == "applied" and job_id:
            # Linked as results come (committed with the next progress flush): a crash keeps what was applied.
            db.query(Proposal).filter(Proposal.id == pid).update({"applied_job_id": job_id}, synchronize_session=False)
        for counters in (live, acc):
            if counters:
                counters["done"] += 1
                counters[status] = counters.get(status, 0) + 1
        item = {"at": datetime.now(timezone.utc), "resource_id": m["resource_id"], "name": m["name"] or arn,
                "resource_type": m["resource_type"], "account": acc.get("name", "?"), "status": status}
        if status in ("failed", "unreachable"):
            info = classify(err)
            prop = db.get(Proposal, pid)
            handled = (prop.meta.get("failure") or {}).get("handled") if prop else None
            c = causes.setdefault((info["cause"], info["action"]), {
                "cause": info["cause"], "action": info["action"], "resource_policy": info["resource_policy"],
                "count": 0, "handled": 0, "types": Counter(), "sample": scrub(err)[:300]})
            c["count"] += 1
            c["handled"] += 1 if handled else 0
            c["types"][m["resource_type"]] += 1
            item |= {"cause": info["cause"], "action": info["action"], "handled": handled, "error": scrub(err)[:300]}
        if status != "skipped":
            live["recent"] = ([item] + live["recent"])[:RECENT_MAX]
        flush()

    out = rs.apply_many(db, ids, actor, auto_approve=auto_approve, max_parallel=max_parallel,
                        on_result=on_result, cancel=cancel)
    db.commit()
    live["aborted"] = [{"account": accounts.get(a["account_id"], "?"), "error": scrub(a["error"])} for a in out["aborted"]]
    live["guards"] = out["guards"]
    live["read_only"] = [accounts.get(a["account_id"], "?") for a in out["read_only_accounts"]]
    if tripped := out["access_denied"]:
        live["access_denied"] = [t | {"error": scrub(t["error"])} for t in tripped]
    flush(force=True)
    return live | {"errors": out["errors"][:200], "cancelled": out["cancelled"]}
