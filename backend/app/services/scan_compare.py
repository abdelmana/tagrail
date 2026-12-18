"""Deep diff between two scans: what happened to the inventory between scan A (excluded) and scan B (included).

Events are aggregated over every finished scan of the window, restricted to the accounts both scans covered.
"Flow" counts every event; "net" collapses each resource to its outcome over the window (a regression fixed later is
"resolved in window", a resource created then deleted is "ephemeral")."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import literal
from sqlalchemy.orm import Session

from ..models.inventory import Resource, ResourceEvent, ScanRun
from . import fleet_state, regression_revert, resource_state

DONE = ("success", "partial")
SCAN_KINDS = ("discovered", "deleted", "regression", "fixed", "rescored", "tags_changed")
TAGRAIL_KINDS = ("remediated", "rolled_back")
FLOW_KEYS = SCAN_KINDS + ("ephemeral", "resolved_in_window")
ITEM_KINDS = FLOW_KEYS + TAGRAIL_KINDS
# Every kind that can change what a scan counts (resource_state): the explanation of a compliance change sums them.
STATE_KINDS = SCAN_KINDS + TAGRAIL_KINDS + ("reappeared", "excluded", "waived", "waiver_lifted")
DRILL_KINDS = ITEM_KINDS + ("reappeared", "excluded", "waived", "waiver_lifted")
# Steps of the explanation cascade, in reading order. `other` = residual (events without state, failed regions...).
CASCADE_STEPS = ("discovered", "deleted", "regression", "fixed", "remediated", "rolled_back", "rescored", "tags_changed",
                 "reappeared", "excluded", "waivers", "accounts_in", "accounts_out", "other")
_STEP_OF = {"waived": "waivers", "waiver_lifted": "waivers", "unknown": "other"}
NO_ACTOR = "__none__"

# Same churn rule as the Scan Center (routers/inventory.py): balanced creations / deletions of one type.
ROTATION_MIN = 10
ROTATION_RATIO = 0.8


class CompareError(ValueError):
    pass


def previous_scan(db: Session, s: ScanRun) -> ScanRun | None:
    """Previous finished scan, preferring the same scope (agents scan one account, manual scans all of them)."""
    q = db.query(ScanRun).filter(ScanRun.started_at < s.started_at, ScanRun.status.in_(DONE))
    return q.filter(ScanRun.account_ids_json == s.account_ids_json).order_by(ScanRun.started_at.desc()).first() \
        or q.order_by(ScanRun.started_at.desc()).first()


def resolve(db: Session, from_id: str | None, to_id: str | None) -> tuple[ScanRun | None, ScanRun | None]:
    to = db.get(ScanRun, to_id) if to_id else \
        db.query(ScanRun).filter(ScanRun.status.in_(DONE)).order_by(ScanRun.started_at.desc()).first()
    if to_id and to is None:
        raise LookupError("Scan B not found.")
    frm = db.get(ScanRun, from_id) if from_id else (previous_scan(db, to) if to else None)
    if from_id and frm is None:
        raise LookupError("Scan A not found.")
    if frm and to:
        if frm.status not in DONE or to.status not in DONE:
            raise CompareError("Both scans must be finished.")
        if frm.started_at >= to.started_at:
            raise CompareError("Scan A must be older than scan B.")
    return frm, to


def _by_account(s: ScanRun) -> dict[str, dict]:
    return json.loads(s.by_account_json or "{}")


def _snapshot(rows: list[dict]) -> dict:
    total = sum(r.get("total", 0) for r in rows)
    compliant = sum(r.get("compliant", 0) for r in rows)
    score = round(sum(r.get("score", 0) * r.get("total", 0) for r in rows) / total, 1) if total else None
    return {"total": total, "compliant": compliant, "non_compliant": total - compliant, "score": score,
            "rate": round(100 * compliant / total, 1) if total else None}


def _snap_at(acc: dict, fallback: datetime) -> datetime:
    """Snapshot instant of an account in a scan (`at`, scans since migration 0019), else the given bound."""
    at = acc.get("at")
    return fleet_state._aware(datetime.fromisoformat(at)) if at else fallback


def _windows(pairs) -> list:
    """[(scan A started, scan B started, A done, B done, acc A, acc B, account)] -> windows grouped by bounds."""
    grouped: dict[tuple, set[str]] = {}
    for lo, hi, lo_done, hi_done, acc_a, acc_b, account in pairs:
        grouped.setdefault((lo, hi, _snap_at(acc_a, lo_done), _snap_at(acc_b, hi_done)), set()).add(account)
    return [(*bounds, accs) for bounds, accs in grouped.items()]


def _window_events(db: Session, frm: ScanRun, to: ScanRun, scope: set[str], account_id: str | None = None,
                   light: bool = False):
    accounts = {account_id} & scope if account_id else scope
    a_acc, b_acc = _by_account(frm), _by_account(to)
    return _events(db, _windows((frm.started_at, to.started_at, frm.finished_at or frm.started_at,
                                 to.finished_at or to.started_at, a_acc[acc], b_acc[acc], acc) for acc in accounts), light)


def _events(db: Session, windows, light: bool = False) -> list:
    """Events of each window (lo_start, hi_start, lo_done, hi_done, accounts): events of the scans started in
    (lo_start, hi_start], events outside any scan (Tagrail actions, waivers, refresh, re-evaluation) in
    (lo_done, hi_done], on those accounts only. `light` skips the JSON columns (counts only)."""
    heavy = (ResourceEvent.detail_json, ResourceEvent.before_tags_json, ResourceEvent.after_tags_json)
    if light:
        heavy = tuple(literal(None).label(c.key) for c in heavy)
    cols = (ResourceEvent.id, ResourceEvent.resource_id, ResourceEvent.kind, ResourceEvent.at, ResourceEvent.actor, *heavy,
            ResourceEvent.in_scope_before, ResourceEvent.in_scope_after, ResourceEvent.compliant_before,
            ResourceEvent.compliant_after, Resource.account_id, Resource.resource_type)
    base = lambda accounts: db.query(*cols).join(Resource, Resource.id == ResourceEvent.resource_id) \
        .filter(Resource.account_id.in_(accounts), ResourceEvent.kind.in_(STATE_KINDS))  # noqa: E731
    rows = []
    by_scans: dict[tuple, set[str]] = {}
    for lo, hi, lo_done, hi_done, accounts in windows:
        if not accounts:
            continue
        by_scans.setdefault((lo, hi), set()).update(accounts)
        rows += base(accounts).filter(ResourceEvent.scan_id.is_(None), ResourceEvent.at > lo_done,
                                      ResourceEvent.at <= hi_done).all()
    for (lo, hi), accounts in by_scans.items():
        scan_ids = [i for (i,) in db.query(ScanRun.id).filter(
            ScanRun.started_at > lo, ScanRun.started_at <= hi, ScanRun.status.in_(DONE))]
        if scan_ids:
            rows += base(accounts).filter(ResourceEvent.scan_id.in_(scan_ids)).all()
    return sorted(rows, key=lambda r: r.at)


def _resolves(e) -> bool:
    return e.kind in ("fixed", "remediated") or (e.kind == "rescored" and e.compliant_after is not False)


def _net(rows) -> dict[str, tuple[str, object]]:
    """resource_id -> (net kind, last event of that kind). Resources whose net outcome is nothing are dropped."""
    timeline: dict[str, list] = {}
    for r in rows:
        if r.kind in ITEM_KINDS:
            timeline.setdefault(r.resource_id, []).append(r)
    out: dict[str, tuple[str, object]] = {}
    for rid, evs in timeline.items():
        kinds = [e.kind for e in evs]
        last = {e.kind: e for e in evs}
        if "discovered" in kinds and kinds[-1] == "deleted":
            out[rid] = ("ephemeral", last["deleted"])
        elif "discovered" in kinds:
            out[rid] = ("discovered", last["discovered"])
        elif kinds[-1] == "deleted":
            out[rid] = ("deleted", last["deleted"])
        elif "regression" in kinds:
            after = evs[len(kinds) - 1 - kinds[::-1].index("regression") + 1:]
            if any(_resolves(e) for e in after):
                out[rid] = ("resolved_in_window", last["regression"])
            else:
                out[rid] = ("regression", last["regression"])
        else:
            for k in ("fixed", "rescored", "remediated", "rolled_back", "tags_changed"):
                if k in kinds:
                    out[rid] = (k, last[k])
                    break
    return out


def _counts(rows, net: dict) -> tuple[dict, dict]:
    flow = dict.fromkeys(ITEM_KINDS, 0)
    for r in rows:
        if r.kind in flow:
            flow[r.kind] += 1
    nets = dict.fromkeys(ITEM_KINDS, 0)
    for kind, _ in net.values():
        nets[kind] += 1
    flow["ephemeral"], flow["resolved_in_window"] = nets["ephemeral"], nets["resolved_in_window"]
    return flow, nets


def explain(rows) -> dict[str, dict]:
    """What each kind of event brought to the counts: {kind: {events, d_total, d_compliant}}. Over the window of a
    rescanned account the sums equal the change of its snapshot. Events older than migration 0019 carry no state: `unknown`."""
    out: dict[str, dict] = {}
    for r in rows:
        d = resource_state.delta(r)
        e = out.setdefault(r.kind if d is not None else "unknown", {"events": 0, "d_total": 0, "d_compliant": 0})
        e["events"] += 1
        if d is not None:
            e["d_total"] += d[0]
            e["d_compliant"] += d[1]
    return out


def _steps(rows, a: dict, b: dict) -> dict[str, list[int]]:
    """Cascade steps of one account: {step: [events, Δ total, Δ compliant]}; `other` takes what the events don't
    explain of the snapshot change, so that the steps always add up to it."""
    out: dict[str, list[int]] = {}
    for kind, e in explain(rows).items():
        s = out.setdefault(_STEP_OF.get(kind, kind), [0, 0, 0])
        s[0] += e["events"]
        s[1] += e["d_total"]
        s[2] += e["d_compliant"]
    rest_t = b.get("total", 0) - a.get("total", 0) - sum(s[1] for s in out.values())
    rest_c = b.get("compliant", 0) - a.get("compliant", 0) - sum(s[2] for s in out.values())
    if rest_t or rest_c:
        o = out.setdefault("other", [0, 0, 0])
        o[1] += rest_t
        o[2] += rest_c
    return out


def _cascade(a: dict, b: dict, steps: dict[str, list[int]]) -> dict | None:
    """Rate A → rate B: each step brings (ΔC − r_A·ΔT) / T_B, linear in the deltas, so the steps sum exactly."""
    t_a, c_a, t_b, c_b = a.get("total", 0), a.get("compliant", 0), b.get("total", 0), b.get("compliant", 0)
    if not t_a or not t_b:
        return None
    r_a = c_a / t_a
    out = []
    for kind in CASCADE_STEPS:
        s = steps.get(kind)
        if s and (s[0] if kind != "other" else s[1] or s[2]):
            out.append({"kind": kind, "events": s[0], "d_total": s[1], "d_compliant": s[2],
                        "d_rate": round(100 * (s[2] - r_a * s[1]) / t_b, 4)})
    return {"a": {"total": t_a, "compliant": c_a, "rate": round(100 * r_a, 4)},
            "b": {"total": t_b, "compliant": c_b, "rate": round(100 * c_b / t_b, 4)}, "steps": out}


def _add(into: dict[str, list[int]], steps: dict[str, list[int]]) -> None:
    for k, s in steps.items():
        into[k] = [x + y for x, y in zip(into.get(k, [0, 0, 0]), s)]


def cascade(per_rows: dict[str, list], a_acc: dict, b_acc: dict, scope: set[str]) -> tuple[dict | None, dict[str, dict | None]]:
    """Global cascade (every account of A → every account of B, joined / left accounts as steps) and per account."""
    total: dict[str, list[int]] = {}
    per: dict[str, dict | None] = {}
    for acc in scope:
        steps = _steps(per_rows.get(acc, []), a_acc[acc], b_acc[acc])
        per[acc] = _cascade(a_acc[acc], b_acc[acc], steps)
        _add(total, steps)
    for key, accs, sign in (("accounts_in", set(b_acc) - scope, 1), ("accounts_out", set(a_acc) - scope, -1)):
        src = b_acc if sign > 0 else a_acc
        if accs:
            total[key] = [len(accs), sign * sum(src[x].get("total", 0) for x in accs),
                          sign * sum(src[x].get("compliant", 0) for x in accs)]
    sums = lambda src: {f: sum(v.get(f, 0) for v in src.values()) for f in ("total", "compliant")}  # noqa: E731
    return _cascade(sums(a_acc), sums(b_acc), total), per


def _dimension_keys(r, dims: set[str]) -> set[str]:
    detail = json.loads(r.detail_json or "{}")
    if r.kind == "regression":
        return set(detail.get("new_violations") or []) | ((set(detail.get("removed_keys") or []) |
                                                           set(detail.get("changed_keys") or [])) & dims)
    if r.kind == "discovered":
        return set(detail.get("violations") or [])
    before = json.loads(r.before_tags_json or "{}")
    after = json.loads(r.after_tags_json or "{}")
    return {k for k in dims if before.get(k) != after.get(k)}


def compare(db: Session, frm: ScanRun, to: ScanRun, names: dict[str, str], dims: set[str],
            account_id: str | None = None, explain: bool = False) -> dict:
    a_acc, b_acc = _by_account(frm), _by_account(to)
    scope = set(a_acc) & set(b_acc)
    rows = _window_events(db, frm, to, scope, light=not account_id)
    out = {
        "scope": {"accounts": len(scope), "partial_overlap": set(a_acc) != set(b_acc),
                  "only_a": sorted(names.get(a, a_acc[a].get("name", "")) for a in set(a_acc) - scope),
                  "only_b": sorted(names.get(a, b_acc[a].get("name", "")) for a in set(b_acc) - scope)},
        **_summary(rows, a_acc, b_acc, scope, names, dims, account_id, explain=explain),
        "scans_in_window": db.query(ScanRun).filter(
            ScanRun.started_at > frm.started_at, ScanRun.started_at <= to.started_at, ScanRun.status.in_(DONE)).count(),
    }
    return out


def _summary(rows, a_acc: dict, b_acc: dict, scope: set[str], names: dict[str, str], dims: set[str],
             account_id: str | None, extra: dict[str, dict] | None = None, explain: bool = False) -> dict:
    net = _net(rows)
    flow, nets = _counts(rows, net)
    per_rows: dict[str, list] = {}
    for r in rows:
        per_rows.setdefault(r.account_id, []).append(r)
    whole, per = cascade(per_rows, a_acc, b_acc, scope) if explain else (None, {})
    by_account = []
    for acc in sorted(scope, key=lambda a: (b_acc[a].get("name") or names.get(a, ""), a)):
        acc_rows = per_rows.get(acc, [])
        acc_net = {rid: v for rid, v in net.items() if v[1].account_id == acc}
        f, n = _counts(acc_rows, acc_net)
        by_account.append({"id": acc, "name": b_acc[acc].get("name") or names.get(acc, ""),
                           "a": _snapshot([a_acc[acc]]), "b": _snapshot([b_acc[acc]]), "flow": f, "net": n,
                           **((extra or {}).get(acc) or {}), **({"cascade": per[acc]} if explain else {})})
    out = {
        "totals": {"a": _snapshot([a_acc[a] for a in scope]), "b": _snapshot([b_acc[a] for a in scope])},
        "flow": flow, "net": nets, "by_account": by_account,
    }
    if explain:
        out["cascade"] = whole
    if account_id:
        out["breakdown"] = breakdown(rows, net, account_id, dims)
    return out


def fleet_pair(db: Session, at_from: datetime, at_to: datetime):
    """Fleet states at A and B (enabled accounts) and the event windows of the accounts both states hold."""
    if at_from >= at_to:
        raise CompareError("Date A must be older than date B.")
    accounts = set(fleet_state.enabled_accounts(db))
    sa, sb = fleet_state.state_at(db, at_from, accounts), fleet_state.state_at(db, at_to, accounts)
    scope = set(sa) & set(sb)
    windows = _windows((sa[acc].started_at, sb[acc].started_at, sa[acc].finished_at or sa[acc].started_at,
                        sb[acc].finished_at or sb[acc].started_at, sa[acc].acc, sb[acc].acc, acc)
                       for acc in scope if sa[acc].scan_id != sb[acc].scan_id)
    return sa, sb, windows


def _only(windows, account_id: str | None):
    return [(*w[:4], w[4] & {account_id}) for w in windows] if account_id else windows


def compare_fleet(db: Session, at_from: datetime, at_to: datetime, names: dict[str, str], dims: set[str],
                  account_id: str | None = None, explain: bool = False) -> dict:
    sa, sb, windows = fleet_pair(db, at_from, at_to)
    if not sa or not sb:
        return {"empty": True}
    scope = set(sa) & set(sb)
    rows = _events(db, windows, light=not account_id)
    late = at_to - timedelta(hours=fleet_state.FLEET_STALE_HOURS)
    brief = lambda e: {"id": e.scan_id, "started_at": e.started_at.isoformat()}  # noqa: E731
    extra = {acc: {"scan_a": brief(sa[acc]), "scan_b": brief(sb[acc]), "not_rescanned": sa[acc].scan_id == sb[acc].scan_id,
                   "stale": sb[acc].started_at < late} for acc in scope}
    a_acc = {k: e.acc for k, e in sa.items()}
    b_acc = {k: e.acc for k, e in sb.items()}
    label = lambda a, src: names.get(a) or src[a].get("name", "")  # noqa: E731
    return {
        "empty": False,
        "scope": {"accounts": len(scope), "partial_overlap": set(sa) != set(sb),
                  "only_a": sorted(label(a, a_acc) for a in set(sa) - scope),
                  "only_b": sorted(label(a, b_acc) for a in set(sb) - scope),
                  "not_rescanned": sorted(a for a in scope if extra[a]["not_rescanned"]),
                  "stale": sorted(a for a in scope if extra[a]["stale"])},
        **_summary(rows, a_acc, b_acc, scope, names, dims, account_id, extra, explain),
        "scans_in_window": db.query(ScanRun).filter(
            ScanRun.started_at > at_from, ScanRun.started_at <= at_to, ScanRun.status.in_(DONE)).count(),
    }


def breakdown(rows, net: dict, account_id: str, dims: set[str]) -> dict:
    by_type: dict[str, dict] = {}
    by_dim: dict[str, dict] = {}
    for rid, (kind, ev) in net.items():
        if ev.account_id != account_id:
            continue
        t = by_type.setdefault(ev.resource_type, {"resource_type": ev.resource_type, **dict.fromkeys(ITEM_KINDS, 0)})
        t[kind] += 1
        if kind in ("regression", "fixed", "remediated", "discovered"):
            for key in _dimension_keys(ev, dims):
                d = by_dim.setdefault(key, {"key": key, "regression": 0, "resolved": 0, "discovered": 0})
                d["resolved" if kind in ("fixed", "remediated") else kind] += 1
    for t in by_type.values():
        d, x = t["discovered"], t["deleted"]
        t["rotation"] = min(d, x) >= ROTATION_MIN and min(d, x) / max(d, x) >= ROTATION_RATIO
    types = sorted(by_type.values(), key=lambda t: (t["rotation"], -t["regression"], -sum(t[k] for k in ITEM_KINDS)))
    return {"by_type": types, "by_dimension": sorted(by_dim.values(), key=lambda d: -(d["regression"] + d["resolved"] + d["discovered"]))}


def items(db: Session, frm: ScanRun, to: ScanRun, kind: str, names: dict[str, str], dims: set[str], *, net: bool = True,
          account_id: str | None = None, resource_type: str | None = None, dimension: str | None = None,
          actor: str | None = None, offset: int = 0, limit: int = 50) -> dict:
    scope = set(_by_account(frm)) & set(_by_account(to))
    rows = _window_events(db, frm, to, scope, account_id)
    return _items(db, rows, kind, names, dims, net=net, resource_type=resource_type, dimension=dimension,
                  actor=actor, offset=offset, limit=limit)


def items_fleet(db: Session, at_from: datetime, at_to: datetime, kind: str, names: dict[str, str], dims: set[str], *,
                net: bool = True, account_id: str | None = None, resource_type: str | None = None,
                dimension: str | None = None, actor: str | None = None, offset: int = 0, limit: int = 50) -> dict:
    _, _, windows = fleet_pair(db, at_from, at_to)
    rows = _events(db, _only(windows, account_id))
    return _items(db, rows, kind, names, dims, net=net, resource_type=resource_type, dimension=dimension,
                  actor=actor, offset=offset, limit=limit)


def _items(db: Session, rows, kind: str, names: dict[str, str], dims: set[str], *, net: bool, resource_type: str | None,
           dimension: str | None, actor: str | None, offset: int, limit: int) -> dict:
    if kind in ITEM_KINDS and (net or kind in ("ephemeral", "resolved_in_window")):
        picked = [ev for k, ev in _net(rows).values() if k == kind]
    else:
        picked = [r for r in rows if r.kind == kind]
    if resource_type:
        picked = [r for r in picked if r.resource_type == resource_type]
    if dimension:
        picked = [r for r in picked if dimension in _dimension_keys(r, dims)]
    actors = Counter(r.actor or None for r in picked).most_common(8)
    actors_total = len(picked)
    if actor:
        picked = [r for r in picked if (r.actor or NO_ACTOR) == actor]
    picked.sort(key=lambda r: r.at, reverse=True)
    page = picked[offset:offset + limit]
    res = {r.id: r for r in db.query(Resource).filter(Resource.id.in_({p.resource_id for p in page}))} if page else {}
    events = {e.id: e for e in db.query(ResourceEvent).filter(ResourceEvent.id.in_([p.id for p in page]))} if page else {}
    out = []
    for p in page:
        r, e = res[p.resource_id], events[p.id]
        detail = e.detail
        before = json.loads(e.before_tags_json or "{}")
        after = json.loads(e.after_tags_json or "{}")
        keys = sorted(_dimension_keys(p, dims))
        out.append({
            "event_id": e.id, "kind": e.kind, "at": e.at.isoformat() if e.at else None, "resource_id": r.id,
            "name": r.name or r.resource_id, "resource_type": r.resource_type, "account": names.get(r.account_id, ""),
            "region": r.region, "compliant": r.compliant, "deleted": r.deleted_at is not None,
            "actor": e.actor, "tool": e.tool, "reason": detail.get("reason"),
            "removed_keys": detail.get("removed_keys", []), "changed_keys": detail.get("changed_keys", []),
            "violations": detail.get("new_violations") or detail.get("violations") or [],
            "dimensions": [{"key": k, "before": before.get(k), "after": after.get(k)} for k in keys],
        })
    if kind == "regression" and out:
        status = regression_revert.list_status(db, [o["event_id"] for o in out])
        for o in out:
            o.update(status.get(o["event_id"]) or {"revertable": False, "revert_status": "deleted", "restore": None})
    return {"kind": kind, "total": len(picked), "offset": offset, "items": out,
            "actors": [{"actor": a, "n": n} for a, n in actors], "actors_total": actors_total}
