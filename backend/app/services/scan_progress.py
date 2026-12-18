"""Live progress of a scan (Scan Center). Collector threads report into memory; the scan thread flushes to the DB."""
from __future__ import annotations

import json
import re
import statistics
import threading
import time
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..ai.redact import scrub
from ..models.inventory import ScanRun

FLUSH_EVERY_S = 1.5
FEED_MAX = 100
DEFAULT_WEIGHTS = {"prepare": 0.01, "collect": 0.78, "persist": 0.14, "attribute": 0.05, "finalize": 0.02}
PHASES = tuple(DEFAULT_WEIGHTS)

_CAUSES = (
    ("AssumeRole", re.compile(r"AssumeRole|ExpiredToken|InvalidClientTokenId|security token|ExternalId", re.I)),
    ("AccessDenied", re.compile(r"AccessDenied|UnauthorizedOperation|not authorized|Forbidden", re.I)),
    ("Throttling", re.compile(r"Throttl|Rate exceeded|TooManyRequests|SlowDown", re.I)),
    ("OptIn", re.compile(r"OptInRequired|not enabled|not subscribed|NoSuchConfigurationRecorder|InvalidRegion", re.I)),
    ("Network", re.compile(r"EndpointConnection|Connect timeout|Read timeout|SSL|ProxyError|Could not connect", re.I)),
)


def error_cause(message: str) -> str:
    return next((name for name, rx in _CAUSES if rx.search(message or "")), "Other")


def _now() -> float:
    return time.monotonic()


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).isoformat()


def mask(aws_id: str | None) -> str:
    return f"••••{aws_id[-4:]}" if aws_id else ""


class ScanProgress:
    """Thread-safe accumulator; flush() serialises it into ScanRun.progress_json (v2 model)."""

    def __init__(self, scan: ScanRun, accounts: list, with_links: bool, history: dict):
        self.lock = threading.Lock()
        self.scan_id = scan.id
        self.t0 = _now()
        self.started_wall = time.time()
        self.last_flush = 0.0
        self.with_links = with_links
        self.seq = 0
        self.feed: list[dict] = []
        self.errors: list[dict] = []
        self.percent = 0.0
        self.eta: float | None = None
        self.activity: dict = {"key": "prepare"}
        self.expected: dict = history.get("pages", {})  # "acc|region|lane" → pages of the last good scan
        self.history_durations: list[float] = history.get("durations", [])
        self.phases = {p: {"status": "pending"} for p in PHASES}
        self.phases["prepare"] = {"status": "running"}
        self.regions = sorted({r for a in accounts for r in a.regions})
        self.accounts: dict[str, dict] = {}
        for a in accounts:
            lanes = {r: {"tags": [("q", 0, 0)], "links": [("q" if with_links else "s", 0, 0)]} for r in a.regions}
            self.accounts[a.id] = {
                "id": a.id, "name": a.name, "masked_id": mask(a.aws_account_id), "status": "queued",
                "started_at": None, "finished_at": None, "resources": 0, "regressions": 0, "error": None,
                "persist_done": 0, "persist_total": 0, "lanes": lanes,
                "inventory_source": a.inventory_source,
            }
        self.counters = {"pages": 0, "items_raw": 0, "excluded": 0, "resources": 0, "compliant": 0, "score_sum": 0.0,
                         "regressions": 0, "fixed": 0, "discovered": 0, "deleted": 0, "superseded": 0}
        self.attr = {"done": 0, "total": 0, "found": 0}

    # ── events from worker threads ────────────────────────────────────────
    def _feed(self, kind: str, level: str, **data) -> None:
        self.seq += 1
        self.feed.append({"seq": self.seq, "at": _iso(), "kind": kind, "level": level, **data})
        del self.feed[:-FEED_MAX]

    def phase(self, name: str, status: str) -> None:
        with self.lock:
            ph = self.phases[name]
            if status == "running" and ph["status"] != "running":
                ph["t0"] = _now()
            if status in ("done", "skipped") and "t0" in ph:
                ph["duration_s"] = round(_now() - ph.pop("t0"), 1)
            ph["status"] = status
            if status == "running":
                self.activity = {"key": name}

    def account_started(self, acc_id: str) -> None:
        with self.lock:
            a = self.accounts[acc_id]
            a["status"], a["started_at"] = "collecting", _iso()
            self._feed("account_started", "info", account=a["name"], n=len(a["lanes"]))

    def lane(self, acc_id: str, region: str, lane: str, state: str, pages: int | None = None, items: int | None = None,
             error: str | None = None) -> None:
        with self.lock:
            a = self.accounts[acc_id]
            st, p0, i0 = a["lanes"][region][lane][0]
            p, i = (p0 if pages is None else pages), (i0 if items is None else items)
            a["lanes"][region][lane] = [(state, p, i)] + ([error] if error else [])
            if pages is not None:
                self.counters["pages"] += max(0, p - p0)
            if items is not None and lane == "tags":
                self.counters["items_raw"] += max(0, i - i0)
            if state == "r":
                self.activity = {"key": f"collect_{lane}", "account": a["name"], "region": region, "page": p}
            if state == "e":
                cause = error_cause(error or "")
                msg = scrub(error or "")[:500]
                if lane == "tags":
                    self.errors.append({"cause": cause, "account": a["name"], "region": region, "message": msg})
                    self._feed("region_error", "bad", account=a["name"], region=region, cause=cause)
                else:
                    self._feed("links_unavailable", "warn", account=a["name"], region=region)

    def account_collected(self, acc_id: str, ok: bool, error: str | None = None) -> None:
        with self.lock:
            a = self.accounts[acc_id]
            if not ok:
                lane_err = next((l[1] for r in a["lanes"].values() for l in (r["tags"],) if len(l) > 1), None)
                a["status"], a["finished_at"], a["error"] = "failed", _iso(), error_cause(error or lane_err or "")
                if error:  # Region-level errors were already recorded by lane().
                    self.errors.append({"cause": a["error"], "account": a["name"], "region": None,
                                        "message": scrub(error)[:500]})
                    self._feed("region_error", "bad", account=a["name"], region=None, cause=a["error"])
            else:
                a["status"] = "persisting"

    def persist_progress(self, acc_id: str, done: int, total: int) -> None:
        with self.lock:
            a = self.accounts[acc_id]
            a["persist_done"], a["persist_total"] = done, total
            self.activity = {"key": "persist", "account": a["name"], "done": done, "total": total}

    def account_done(self, acc_id: str, stats: dict, examples: list[dict]) -> None:
        with self.lock:
            a = self.accounts[acc_id]
            a["status"] = "partial" if any(l[0][0] == "e" for r in a["lanes"].values() for l in (r["tags"],)) else "done"
            a["finished_at"] = _iso()
            a["resources"], a["regressions"] = stats["resources"], stats["regressions"]
            a["persist_done"] = a["persist_total"]
            for k in ("resources", "compliant", "regressions", "fixed", "discovered", "deleted", "excluded", "superseded"):
                self.counters[k] += stats.get(k, 0)
            self.counters["score_sum"] += stats.get("score_sum", 0.0)
            self._feed("account_done", "ok", account=a["name"], n=stats["resources"], d=a_duration(a))
            if stats["regressions"]:
                self._feed("regressions", "bad", account=a["name"], n=stats["regressions"], examples=examples[:3])
            if stats.get("fixed"):
                self._feed("fixed", "ok", account=a["name"], n=stats["fixed"])
            if stats.get("superseded"):
                self._feed("superseded", "info", account=a["name"], n=stats["superseded"])

    def attribution(self, done: int, total: int, found: int, item: dict | None = None) -> None:
        with self.lock:
            self.attr = {"done": done, "total": total, "found": found}
            self.activity = {"key": "attribute", "done": done, "total": total}
            if item:
                self._feed("attribution", "info", **item)

    def finished(self, status: str, score: float, total: int) -> None:
        with self.lock:
            self._feed("done", {"success": "ok", "partial": "warn"}.get(status, "bad"), status=status, n=total, s=score)

    # ── computation ───────────────────────────────────────────────────────
    def _collect_fraction(self) -> float:
        # Each lane weighs its (expected) number of pages, so a small account finishing early does not inflate %.
        lanes: list[tuple[float | None, float]] = []
        for a in self.accounts.values():
            for region, lanes_ in a["lanes"].items():
                for lane, val in lanes_.items():
                    state, pages, _items = val[0]
                    if state == "s":
                        continue
                    exp = self.expected.get(f"{a['id']}|{region}|{lane}")
                    if exp:
                        w = float(max(exp, pages, 1))
                        f = 1.0 if state in ("d", "e") else (min(0.95, pages / w) if state == "r" else 0.0)
                    elif state in ("d", "e"):
                        w, f = float(max(pages, 1)), 1.0
                    elif state == "r":
                        w = pages + 30.0
                        f = min(0.9, pages / w)
                    else:
                        w, f = None, 0.0
                    lanes.append((w, f))
        if not lanes:
            return 0.0
        known = [w for w, _ in lanes if w]
        default = statistics.median(known) if known else 30.0
        den = sum(w or default for w, _ in lanes)
        return sum((w or default) * f for w, f in lanes) / den

    def _persist_fraction(self) -> float:
        parts = []
        for a in self.accounts.values():
            if a["status"] in ("done", "partial", "failed"):
                parts.append(1.0)
            elif a["status"] == "persisting" and a["persist_total"]:
                parts.append(a["persist_done"] / a["persist_total"])
            else:
                parts.append(0.0)
        return sum(parts) / len(parts) if parts else 0.0

    def _compute(self, terminal: bool) -> None:
        if terminal:
            self.percent, self.eta = 100.0, 0.0
            return
        weights = dict(DEFAULT_WEIGHTS)
        if not self.with_links:
            weights["collect"] *= 0.5
        if self.phases["attribute"]["status"] == "skipped":
            weights.pop("attribute")
        total_w = sum(weights.values())
        frac = {
            "prepare": 1.0 if self.phases["prepare"]["status"] == "done" else 0.0,
            "collect": self._collect_fraction(),
            "persist": self._persist_fraction(),
            "attribute": (self.attr["done"] / self.attr["total"]) if self.attr["total"] else
            (1.0 if self.phases["attribute"]["status"] in ("done", "skipped") else 0.0),
            "finalize": 1.0 if self.phases["finalize"]["status"] == "done" else 0.0,
        }
        p = sum(weights[k] * frac[k] for k in weights) / total_w
        self.percent = round(min(99.0, max(self.percent, 100 * p)), 1)
        # Lanes never measured before have no known size: % is a heuristic and a rate-based ETA would be fiction.
        self.calibrating = any(
            val[0][0] in ("q", "r") and not self.expected.get(f"{a['id']}|{region}|{lane}")
            for a in self.accounts.values() for region, lanes in a["lanes"].items() for lane, val in lanes.items()
        )
        if self.calibrating and not self.history_durations:
            self.eta, self.eta_basis = None, "none"
            return
        elapsed = _now() - self.t0
        eta_h = max(5.0, statistics.median(self.history_durations) - elapsed) if self.history_durations else None
        q = self.percent / 100
        eta_r = elapsed * (1 - q) / q if q >= 0.05 and elapsed >= 10 else None
        if eta_h is not None and eta_r is not None:
            eta, self.eta_basis = (1 - q) * eta_h + q * eta_r, "blend"
        elif eta_h is not None:
            eta, self.eta_basis = eta_h, "history"
        elif eta_r is not None:
            eta, self.eta_basis = eta_r, "rate"
        else:
            self.eta, self.eta_basis = None, "none"
            return
        if self.eta is not None:
            eta = min(eta, self.eta * 1.3) if self.eta > 0 else eta
            eta = 0.3 * eta + 0.7 * self.eta
        self.eta = max(0.0, eta)

    def snapshot(self, status: str = "running") -> dict:
        with self.lock:
            self._compute(status != "running")
            elapsed = _now() - self.t0
            accs = list(self.accounts.values())
            ridx = {r: i for i, r in enumerate(self.regions)}
            accounts_out = []
            for a in accs:
                cells = []
                for region, lanes in a["lanes"].items():
                    t, l_ = lanes["tags"], lanes["links"]
                    err = (t[1] if len(t) > 1 else None) or (l_[1] if len(l_) > 1 else None)
                    cells.append([ridx[region], t[0][0], t[0][1], t[0][2], self.expected.get(f"{a['id']}|{region}|tags"),
                                  l_[0][0], l_[0][1], l_[0][2], self.expected.get(f"{a['id']}|{region}|links"),
                                  error_cause(err) if err else None])
                accounts_out.append({k: a[k] for k in ("id", "name", "masked_id", "status", "started_at", "finished_at",
                                                        "resources", "regressions", "error", "persist_done", "persist_total",
                                                        "inventory_source")} | {"cells": cells})
            c = self.counters
            done_accounts = sum(1 for a in accs if a["status"] in ("done", "partial", "failed"))
            phases = {k: {kk: vv for kk, vv in v.items() if kk != "t0"} for k, v in self.phases.items()}
            phases["collect"] |= {"pages": c["pages"], "items": c["items_raw"],
                                  "done": sum(1 for a in accs if a["status"] not in ("queued", "collecting")), "total": len(accs)}
            phases["persist"] |= {"done": done_accounts, "total": len(accs), "resources": c["resources"]}
            phases["attribute"] |= self.attr
            region_cells = [cell for a in accounts_out for cell in a["cells"]]
            return {
                "v": 2, "status": status, "phase": next((p for p in PHASES if self.phases[p]["status"] == "running"), None),
                "activity": self.activity, "percent": self.percent, "eta_s": None if self.eta is None else round(self.eta),
                "eta_basis": getattr(self, "eta_basis", "none"), "calibrating": getattr(self, "calibrating", False),
                "elapsed_s": round(elapsed, 1),
                "rate_items_s": round(c["items_raw"] / elapsed) if elapsed > 1 else 0, "updated_at": _iso(), "seq": self.seq,
                "phases": phases,
                "counters": {
                    "accounts_total": len(accs), "accounts_done": done_accounts,
                    "accounts_failed": sum(1 for a in accs if a["status"] == "failed"),
                    "regions_total": len(region_cells), "regions_done": sum(1 for x in region_cells if x[1] in ("d", "e")),
                    "regions_failed": sum(1 for x in region_cells if x[1] == "e"),
                    "pages": c["pages"], "items_raw": c["items_raw"], "excluded": c["excluded"], "resources": c["resources"],
                    "compliant": c["compliant"],
                    "score_provisional": round(c["score_sum"] / c["resources"], 1) if c["resources"] else None,
                    "regressions": c["regressions"], "fixed": c["fixed"], "discovered": c["discovered"], "deleted": c["deleted"],
                    "superseded": c["superseded"],
                    "errors": len(self.errors),
                },
                "regions": self.regions, "accounts": accounts_out, "errors": self.errors[-200:], "feed": list(self.feed),
                # v1 fields kept for existing consumers.
                "done": done_accounts, "total": len(accs), "resources": c["resources"],
            }

    def flush(self, db: Session, scan: ScanRun, force: bool = False, status: str = "running") -> None:
        if not force and _now() - self.last_flush < FLUSH_EVERY_S:
            return
        self.last_flush = _now()
        scan.progress_json = json.dumps(self.snapshot(status))
        db.commit()


def a_duration(a: dict) -> float | None:
    try:
        start = datetime.fromisoformat(a["started_at"])
        return round((datetime.now(timezone.utc) - start).total_seconds(), 1)
    except (TypeError, ValueError):
        return None


def load_history(db: Session, account_ids: list[str]) -> dict:
    """Expected pages per account/region/lane and durations from recent successful scans (for % and ETA)."""
    pages: dict[str, int] = {}
    durations: list[float] = []
    wanted = set(account_ids)
    for s in db.query(ScanRun).filter(ScanRun.status.in_(("success", "partial")), ScanRun.finished_at.isnot(None)) \
            .order_by(ScanRun.started_at.desc()).limit(10):
        prog = json.loads(s.progress_json or "{}")
        if prog.get("v") != 2:
            continue
        accs = {a["id"] for a in prog.get("accounts", [])}
        if accs == wanted and len(durations) < 5:
            durations.append(prog.get("elapsed_s") or 0)
        regions = prog.get("regions", [])
        for a in prog.get("accounts", []):
            for cell in a.get("cells", []):
                ridx, ts, tp, _ti, _te, ls, lp = cell[:7]
                region = regions[ridx] if ridx < len(regions) else None
                if not region:
                    continue
                if ts == "d":
                    pages.setdefault(f"{a['id']}|{region}|tags", tp)
                if ls == "d":
                    pages.setdefault(f"{a['id']}|{region}|links", lp)
    return {"pages": pages, "durations": [d for d in durations if d > 0]}
