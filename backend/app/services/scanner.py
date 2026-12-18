"""
Inventory scanner: lists resources + tags for each AWS account/region, evaluates them
against the taxonomy, detects regressions / fixes / deletions and attributes regressions.
"""
from __future__ import annotations

import fnmatch
import json
import logging
import re
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session, aliased

from ..database import SessionLocal
from ..models.account import Account
from ..models.inventory import Resource, ResourceEvent, ScanRun
from ..models.remediation import Proposal
from . import attribution, evaluation, iac, notify, regression_lifecycle, resource_state, value_stats, waivers
from .aws_service import aws_client, get_cached_session
from .rules_engine import evaluate, parse_arn
from .scan_progress import FLUSH_EVERY_S, ScanProgress, load_history
from .settings_service import get_platform_settings
from .taxonomy_service import load_taxonomy
from .value_import import service as value_imports

log = logging.getLogger(__name__)

STALE_RUNNING_AFTER = timedelta(hours=3)
REGION_WORKERS = 4  # concurrent regions per account (accounts themselves run in parallel too)


class ScanBusy(Exception):
    def __init__(self, scan_id: str):
        super().__init__(scan_id)
        self.scan_id = scan_id


# Two scans may cover the same account (e.g. agents with overlapping scopes): its inventory is written by one at a time.
_ACCOUNT_LOCKS: dict[str, threading.Lock] = {}
_ACCOUNT_LOCKS_GUARD = threading.Lock()
_SCAN_START_LOCK = threading.Lock()


def account_lock(account_id: str) -> threading.Lock:
    with _ACCOUNT_LOCKS_GUARD:
        return _ACCOUNT_LOCKS.setdefault(account_id, threading.Lock())


def _covers(scan: ScanRun, wanted: set[str], enabled: set[str]) -> bool:
    ids = set(json.loads(scan.account_ids_json or "[]")) or enabled
    return (wanted or enabled) <= ids


def join_or_start(db: Session, account_ids: list[str], trigger: str, actor: str | None) -> tuple[ScanRun, bool]:
    """A running scan already covering these accounts is shared (joined=True); otherwise a new scan row is created.
    The caller runs a new scan itself with run_scan(), or waits for a joined one with wait_for()."""
    with _SCAN_START_LOCK:
        enabled = {a.id for a in db.query(Account.id).filter(Account.enabled.is_(True))}
        cutoff = utcnow() - STALE_RUNNING_AFTER
        for s in db.query(ScanRun).filter(ScanRun.status == "running").order_by(ScanRun.started_at):
            if aware(s.started_at) > cutoff and _covers(s, set(account_ids), enabled):
                return s, True
        scan = ScanRun(id=str(uuid.uuid4()), trigger=trigger, triggered_by=actor, account_ids_json=json.dumps(account_ids))
        db.add(scan)
        db.commit()
        return scan, False


def wait_for(db: Session, scan_id: str, poll_s: float = 2.0) -> ScanRun:
    while True:
        db.expire_all()
        scan = db.get(ScanRun, scan_id)
        if scan is None or scan.status != "running":
            return scan
        time.sleep(poll_s)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ── Collection (network, runs in worker threads) ───────────────────────────

def _collect_tagging_api(session, account: Account, region: str, report=None) -> list[tuple[str, dict]]:
    client = aws_client(session, account, "resourcegroupstaggingapi", region)
    out: list[tuple[str, dict]] = []
    for n, page in enumerate(client.get_paginator("get_resources").paginate(ResourcesPerPage=100), 1):
        for item in page.get("ResourceTagMappingList", []):
            out.append((item["ResourceARN"], {t["Key"]: t["Value"] for t in item.get("Tags", [])}))
        if report:
            report(n, len(out))
    return out


def _collect_config(session, account: Account, region: str, report=None) -> list[tuple[str, dict]]:
    """AWS Config advanced query — also returns resources that were never tagged."""
    client = aws_client(session, account, "config", region)
    out: list[tuple[str, dict]] = []
    token = None
    n = 0
    while True:
        kwargs = {"Expression": "SELECT arn, resourceType, awsRegion, tags", "Limit": 100}
        if token:
            kwargs["NextToken"] = token
        resp = client.select_resource_config(**kwargs)
        for raw in resp.get("Results", []):
            obj = json.loads(raw)
            arn = obj.get("arn")
            if not arn or not arn.startswith("arn:"):
                continue
            tags = {t["key"]: t.get("value", "") for t in obj.get("tags", []) if t.get("key")}
            out.append((arn, tags))
        n += 1
        if report:
            report(n, len(out))
        token = resp.get("NextToken")
        if not token:
            return out


# Network / security containers relate to almost everything: they carry no ownership signal.
LINK_SKIP_TYPES = {
    "AWS::EC2::VPC", "AWS::EC2::Subnet", "AWS::EC2::SecurityGroup", "AWS::EC2::RouteTable", "AWS::EC2::NetworkAcl",
    "AWS::EC2::InternetGateway", "AWS::EC2::VPCEndpoint", "AWS::KMS::Key", "AWS::IAM::Role", "AWS::IAM::Policy",
    "AWS::IAM::User", "AWS::IAM::Group", "AWS::Config::ResourceCompliance",
}
MAX_LINKS = 20


class ConfigIndex(dict):
    """Relationships {arn: [links]} of one region, plus the (resourceType, resourceId) of every resource AWS Config
    currently records there (advanced queries never return deleted resources)."""

    def __init__(self, links: dict, keys: dict[str, tuple[str, str]]):
        super().__init__(links)
        self.keys = keys


def _collect_links(session, account: Account, region: str, report=None) -> ConfigIndex:
    """AWS Config relationships (read-only advanced query), resolved to ARNs: {arn: [{arn, rel, type}]}."""
    client = aws_client(session, account, "config", region)
    ids: dict[tuple, str] = {}
    raw_links: list[tuple[str, list]] = []
    token = None
    n = 0
    while True:
        kwargs = {"Expression": "SELECT arn, resourceId, resourceType, relationships", "Limit": 100}
        if token:
            kwargs["NextToken"] = token
        resp = client.select_resource_config(**kwargs)
        for raw in resp.get("Results", []):
            obj = json.loads(raw)
            arn = obj.get("arn")
            if not arn or not arn.startswith("arn:"):
                continue
            ids[(obj.get("resourceType"), obj.get("resourceId"))] = arn
            if obj.get("relationships"):
                raw_links.append((arn, obj["relationships"]))
        n += 1
        if report:
            report(n, len(ids))
        token = resp.get("NextToken")
        if not token:
            break
    out: dict[str, list[dict]] = {}
    for arn, rels in raw_links:
        links = []
        for r in rels:
            rtype = r.get("resourceType")
            target = ids.get((rtype, r.get("resourceId")))
            if rtype in LINK_SKIP_TYPES or not target or target == arn:
                continue
            links.append({"arn": target, "rel": (r.get("relationshipName") or "")[:80], "type": rtype})
        if links:
            out[arn] = links[:MAX_LINKS]
    return ConfigIndex(out, {arn: key for key, arn in ids.items()})


CONFIRM_BATCH = 20  # ListDiscoveredResources: at most 20 resource ids per call
CONFIRM_MAX_CALLS = 100  # per region and scan; confirmed ghosts are not checked again, the rest goes to the next scan
_ID_RULES = {
    "arn": lambda arn: arn,
    "id": lambda arn: parse_arn(arn)["id"],
    "last": lambda arn: re.split(r"[/:]", arn)[-1],
}


def config_naming(keys: dict[str, tuple[str, str]]) -> dict[str, tuple[str, str]]:
    """How AWS Config names each ARN type it records: {arn type: (Config resourceType, id rule)}, learnt from the
    resources it records. Types with several Config types or no consistent id rule are left out (never checked)."""
    samples: dict[str, list] = defaultdict(list)
    for arn, (ctype, cid) in keys.items():
        t = parse_arn(arn)["type"]
        if t and len(samples[t]) < 50:
            samples[t].append((arn, ctype, cid))
    out = {}
    for t, rows in samples.items():
        ctypes = {c for _, c, _ in rows}
        rule = next((name for name, fn in _ID_RULES.items() if all(fn(a) == cid for a, _, cid in rows)), None)
        if len(ctypes) == 1 and rule:
            out[t] = (ctypes.pop(), rule)
    return out


def _confirm_deleted(session, account: Account, region: str, items: list[tuple[str, dict]], index: ConfigIndex,
                     skip: set[str]) -> dict[str, str]:
    """Tagging API ARNs of this region that AWS Config no longer records and reports deleted: {arn: deletion time}.
    Positive evidence only: a resource Config never recorded (type not recorded, alias, version…) stays in scope."""
    naming = config_naming(index.keys)
    todo: dict[str, dict[str, str]] = defaultdict(dict)  # Config type → {Config id: arn}
    for arn, _tags in items:
        p = parse_arn(arn)
        if arn in index.keys or arn in skip or p["region"] != region or p["type"] not in naming:
            continue
        ctype, rule = naming[p["type"]]
        todo[ctype][_ID_RULES[rule](arn)] = arn
    if not todo:
        return {}
    client = aws_client(session, account, "config", region)
    gone: dict[str, str] = {}
    calls = 0
    for ctype, by_id in todo.items():
        ids = list(by_id)
        for i in range(0, len(ids), CONFIRM_BATCH):
            if calls >= CONFIRM_MAX_CALLS:
                return gone
            calls += 1
            try:
                resp = client.list_discovered_resources(resourceType=ctype, resourceIds=ids[i:i + CONFIRM_BATCH],
                                                        includeDeletedResources=True)
            except Exception as e:  # noqa: BLE001 — permission or unsupported type: these resources stay in scope
                log.info("AWS Config deletion check skipped for %s/%s %s: %s", account.name, region, ctype, e)
                break
            for r in resp.get("resourceIdentifiers", []):
                arn, when = by_id.get(r.get("resourceId")), r.get("resourceDeletionTime")
                if arn and when:
                    gone[arn] = when.isoformat() if hasattr(when, "isoformat") else str(when)
    return gone


def _collect_account(account: Account, with_links: bool = False, progress=None, known_gone: set[str] | None = None) -> dict:
    result = {"regions": {}, "links": {}, "errors": [], "gone": {}, "config_arns": set()}
    if progress:
        progress.account_started(account.id)
    try:
        session = get_cached_session(account)
    except Exception as e:  # noqa: BLE001
        result["errors"].append({"account": account.name, "region": None, "error": str(e)})
        if progress:
            progress.account_collected(account.id, False, str(e))
        return result
    collector = _collect_config if account.inventory_source == "config" else _collect_tagging_api
    regions = account.regions
    collected: dict[str, list] = {}

    def run(fn, kind: str, region: str):
        if progress:
            progress.lane(account.id, region, kind, "r", 0, 0)
        report = (lambda p, i: progress.lane(account.id, region, kind, "r", p, i)) if progress else None
        return fn(session, account, region, report)

    with ThreadPoolExecutor(max_workers=max(1, min(len(regions) * (2 if with_links else 1), REGION_WORKERS)),
                            thread_name_prefix=f"scan-{account.name[:16]}") as pool:
        futures = {pool.submit(run, collector, "tags", r): ("tags", r) for r in regions}
        if with_links:
            futures |= {pool.submit(run, _collect_links, "links", r): ("links", r) for r in regions}
        for fut in as_completed(futures):
            kind, region = futures[fut]
            try:
                if kind == "tags":
                    collected[region] = fut.result()
                else:
                    result["links"][region] = fut.result()
                if progress:
                    progress.lane(account.id, region, kind, "d")
            except Exception as e:  # noqa: BLE001
                if progress:
                    progress.lane(account.id, region, kind, "e", error=str(e))
                if kind == "tags":
                    result["errors"].append({"account": account.name, "region": region, "error": str(e)[:500]})
                else:  # Config not recorded in this region / no permission: links are a bonus, not a scan failure.
                    log.info("AWS Config relationships unavailable for %s/%s: %s", account.name, region, e)
    # Keep the configured region order: global ARNs (S3, IAM…) are attributed to the first region listing them.
    result["regions"] = {r: collected[r] for r in regions if r in collected}
    indexes = {r: i for r, i in result["links"].items() if isinstance(i, ConfigIndex)}
    for i in indexes.values():
        result["config_arns"] |= i.keys.keys()
    if account.inventory_source != "config":
        # The Tagging API keeps records of some deleted resources: AWS Config tells which ones are gone.
        for region, items in result["regions"].items():
            if region in indexes:
                try:
                    result["gone"] |= _confirm_deleted(session, account, region, items, indexes[region], known_gone or set())
                except Exception as e:  # noqa: BLE001
                    log.info("AWS Config deletion check failed for %s/%s: %s", account.name, region, e)
    if progress:
        progress.account_collected(account.id, bool(result["regions"]))
    return result


# ── Persistence & diff (main thread) ───────────────────────────────────────

NOT_FOUND = "__not_found__"  # stale Tagging API records AWS confirmed gone
CONFIG_DELETED = "__config_deleted__"  # stale Tagging API records AWS Config reports deleted
CONFIG_GONE_REASON = "deleted_in_config"
NO_TYPE = "__no_type__"  # ARNs without a resource type


def exclusion_of(rtype: str, arn: str, settings) -> str | None:
    """The configured pattern that puts this resource out of scope, if any."""
    for p in settings.excluded_types:
        if fnmatch.fnmatchcase(rtype.lower(), p.lower()):
            return p
    return next((p for p in settings.excluded_arn_patterns if fnmatch.fnmatchcase(arn, p)), None)


def hide_excluded(db: Session, settings) -> int:
    """Hide stored resources matching the current exclusions (no 'deleted' event: they still exist on AWS)."""
    now, hidden = utcnow(), 0
    for res in db.query(Resource).filter(Resource.deleted_at.is_(None)).yield_per(1000):
        pattern = exclusion_of(parse_arn(res.arn)["type"] or res.resource_type or "", res.arn, settings)
        if pattern:
            before = resource_state.of(res)
            res.deleted_at = now
            resource_state.stamp(_event(db, res, None, "excluded", now, detail={"pattern": pattern}), before,
                                 resource_state.of(res))
            hidden += 1
    return hidden


def _tagrail_fixed_keys(db: Session, resource_id: str) -> set[str]:
    """Tag keys Tagrail has set on this resource through applied (not rolled back) proposals."""
    keys: set[str] = set()
    for (raw,) in db.query(Proposal.changes_json).filter(Proposal.resource_id == resource_id, Proposal.status == "applied"):
        keys |= {c["key"] for c in json.loads(raw or "[]") if c.get("op", "set") == "set" and c.get("key")}
    return keys


def _event(db: Session, res: Resource, scan_id: str | None, kind: str, now: datetime, before=None, after=None,
           detail=None) -> ResourceEvent:
    ev = ResourceEvent(
        id=str(uuid.uuid4()), resource_id=res.id, scan_id=scan_id, kind=kind, at=now,
        before_tags_json=json.dumps(before) if before is not None else None,
        after_tags_json=json.dumps(after) if after is not None else None,
        detail_json=json.dumps(detail or {}),
    )
    db.add(ev)
    return ev


def _chain(db: Session, res: Resource, scan_id: str, now: datetime, before: resource_state.State,
           main: ResourceEvent | None, reappeared: bool) -> None:
    """State change of a known resource over this scan (waiver expiry aside): back in the inventory first, then its
    evaluation. A compliance change without any other event is a re-score by the taxonomy (downwards)."""
    after = resource_state.of(res)
    cur = before
    if reappeared:
        nxt = (after[0], cur[1], cur[2])
        resource_state.stamp(_event(db, res, scan_id, "reappeared", now, after=res.tags), cur, nxt)
        cur = nxt
    if main is not None:
        resource_state.stamp(main, cur, after)
    elif cur[0] and cur[1] != after[1]:
        resource_state.stamp(_event(db, res, scan_id, "rescored", now, before=res.tags, after=res.tags), cur, after)


def _persist_account(db: Session, scan: ScanRun, tax, settings, account: Account, collected: dict, agg: dict, regressions: list,
                     progress=None) -> None:
    now = utcnow()
    first_scan = account.last_scan_at is None
    existing = {r.arn: r for r in db.query(Resource).filter(Resource.account_id == account.id)}
    seen: set[str] = set()
    iac_rules = settings.iac_rules
    acc_stats = agg["by_account"].setdefault(account.id, {
        "name": account.name, "aws_account_id": account.aws_account_id, "total": 0, "compliant": 0, "score_sum": 0,
        "at": now.isoformat(),  # snapshot time of this account: bound of the events that explain its change
    })
    st = {"resources": 0, "compliant": 0, "score_sum": 0.0, "regressions": 0, "fixed": 0, "discovered": 0,
          "deleted": 0, "excluded": 0}
    examples: list[dict] = []
    gone, config_arns = collected.get("gone") or {}, collected.get("config_arns") or set()
    total_items = sum(len(items) for items in collected["regions"].values())
    processed = 0
    excluded = agg.setdefault("excluded", {}).setdefault(account.id, {})

    def skip(pattern: str, rtype: str) -> None:
        st["excluded"] += 1
        by_type = excluded.setdefault(pattern, {})
        by_type[rtype or "?"] = by_type.get(rtype or "?", 0) + 1

    for region, items in collected["regions"].items():
        region_links = collected.get("links", {}).get(region)
        for arn, tags in items:
            processed += 1
            if progress and processed % 500 == 0:
                progress.persist_progress(account.id, processed, total_items)
                progress.flush(db, scan)
            if arn in seen:
                continue
            p = parse_arn(arn)
            rtype = p["type"]
            rule = exclusion_of(rtype, arn, settings) if rtype else NO_TYPE
            if rule:
                skip(rule, rtype)
                continue
            seen.add(arn)
            res = existing.get(arn)
            if res is not None and res.gone_reason == CONFIG_GONE_REASON and arn in config_arns:
                res.gone_reason = None  # AWS Config records it again: recreated under the same ARN
            if arn in gone and res is not None and not res.gone_reason:
                before = resource_state.of(res)
                res.gone_reason = CONFIG_GONE_REASON
                if res.deleted_at is None:
                    res.deleted_at = now
                    ev = _event(db, res, scan.id, "deleted", now, before=res.tags,
                                detail={"reason": CONFIG_GONE_REASON, "deleted_at": gone[arn]})
                    resource_state.stamp(ev, before, resource_state.of(res))
                    regression_lifecycle.close(db, res.id, "deleted", now, ev)
                    st["deleted"] += 1
            if arn in gone or (res is not None and res.gone_reason):
                # A stale Tagging API record: AWS answered "not found" to a write, or AWS Config reports it deleted.
                config = arn in gone or res.gone_reason == CONFIG_GONE_REASON
                skip(CONFIG_DELETED if config else NOT_FOUND, rtype)
                continue
            ev = evaluate(tax, rtype, tags, settings.ignored_tag_prefixes)
            vkeys = sorted({v.key for v in ev.violations})
            before, main, reappeared = None, None, False

            if res is None:
                res = Resource(id=str(uuid.uuid4()), arn=arn, account_id=account.id, first_seen_at=now)
                db.add(res)
                if not first_scan:
                    db.flush()
                    agg["discovered"] += 1
                    st["discovered"] += 1
                    # First sighting is never a regression, even when non-compliant.
                    main = _event(db, res, scan.id, "discovered", now, after=tags,
                                  detail={"compliant": ev.compliant, "violations": vkeys})
            else:
                before = resource_state.of(res)
                old_tags = res.tags
                old_keys = {k for k in (res.violation_keys or "").split(",") if k}
                tags_changed = old_tags != tags
                if res.deleted_at is not None:
                    res.deleted_at = None
                    reappeared = True
                new_violations = sorted(set(vkeys) - old_keys)
                reverted = []
                if tags_changed and not ev.compliant and not res.compliant and new_violations:
                    reverted = sorted(set(new_violations) & _tagrail_fixed_keys(db, res.id))
                if tags_changed and not ev.compliant and (res.compliant or reverted):
                    removed = sorted(set(old_tags) - set(tags))
                    changed = sorted(k for k in set(old_tags) & set(tags) if old_tags[k] != tags[k])
                    e = _event(db, res, scan.id, "regression", now, before=old_tags, after=tags, detail={
                        "reason": "tags_changed" if res.compliant else "tagrail_fix_reverted",
                        "removed_keys": removed, "changed_keys": changed, "new_violations": new_violations,
                        **({"reverted_keys": reverted} if reverted else {}),
                    })
                    regressions.append((e.id, res.id))
                    main = e
                    st["regressions"] += 1
                    if len(examples) < 3:
                        dim = new_violations[0] if new_violations else (removed + changed + [None])[0]
                        examples.append({"resource_id": res.id, "name": (tags.get("Name") or p["id"].split("/")[-1])[:80],
                                         "dimension": dim, "before": old_tags.get(dim) if dim else None,
                                         "after": tags.get(dim) if dim else None})
                elif not res.compliant and ev.compliant:
                    if tags_changed:
                        agg["fixed"] += 1
                        st["fixed"] += 1
                    # Same tags, now compliant: the referential changed, nobody corrected anything.
                    kind = "fixed" if tags_changed else "rescored"
                    closing = main = _event(db, res, scan.id, kind, now, before=old_tags, after=tags)
                    if regression_lifecycle.close(db, res.id, kind, now, closing) and kind == "fixed":
                        agg.setdefault("fix_closures", []).append((closing.id, res.id))
                    db.query(Proposal).filter(Proposal.resource_id == res.id, Proposal.status.in_(("pending", "approved"))) \
                        .update({"status": "superseded"}, synchronize_session=False)
                elif tags_changed:
                    main = _event(db, res, scan.id, "tags_changed", now, before=old_tags, after=tags)
                if res.compliant != ev.compliant:
                    res.status_changed_at = now

            res.aws_account_id = p["account"] or account.aws_account_id
            res.region = p["region"] or region
            res.service = p["service"]
            res.resource_type = rtype
            res.resource_id = p["id"]
            res.name = tags.get("Name") or p["id"].split("/")[-1]
            res.tags_json = json.dumps(tags)
            if region_links is not None:
                res.links_json = json.dumps(region_links.get(arn, []))
            evaluation.store(res, ev)
            iac.apply(res, iac_rules, tags)
            res.last_seen_at = now
            res.last_scan_id = scan.id
            if before is not None:
                _chain(db, res, scan.id, now, before, main, reappeared)
            elif main is not None:
                resource_state.stamp(main, resource_state.OUT, resource_state.of(res))
            if res.waived and res.waiver_until and aware(res.waiver_until) < now:
                # Review date reached: back in scope (an automatic waiver gets its write retried).
                waivers.clear(res, db, "tagrail", {"expired": True}, scan_id=scan.id, at=now)

            if res.waived:
                continue
            agg["total"] += 1
            agg["score_sum"] += ev.score
            st["resources"] += 1
            st["score_sum"] += ev.score
            st["compliant"] += int(ev.compliant)
            acc_stats["total"] += 1
            acc_stats["score_sum"] += ev.score
            svc = agg["by_service"].setdefault(p["service"], {"total": 0, "compliant": 0})
            svc["total"] += 1
            sl = agg["by_slice"].setdefault(f"{account.id}|{rtype}", [0, 0, 0.0, 0, 0])
            sl[0] += 1
            sl[2] += ev.score
            if res.managed_by == "iac":
                sl[3] += 1
            elif res.managed_by == "manual":
                sl[4] += 1
            if ev.compliant:
                agg["compliant"] += 1
                acc_stats["compliant"] += 1
                svc["compliant"] += 1
                sl[1] += 1
            for v in ev.violations:
                d = agg["by_dimension"].setdefault(v.key, {"missing": 0, "invalid": 0})
                d["missing" if v.code in ("missing", "rule_requires") else "invalid"] += 1

    scanned_regions = set(collected["regions"].keys())
    for arn, res in existing.items():
        if arn not in seen and res.deleted_at is None and res.region in scanned_regions | {""}:
            before = resource_state.of(res)
            res.deleted_at = now
            closing = None
            pattern = exclusion_of(parse_arn(arn)["type"], arn, settings)
            if pattern is None:
                closing = gone = _event(db, res, scan.id, "deleted", now, before=res.tags)
                st["deleted"] += 1
            else:  # still on AWS, out of scope since the exclusions changed
                gone = _event(db, res, scan.id, "excluded", now, detail={"pattern": pattern})
            resource_state.stamp(gone, before, resource_state.of(res))
            regression_lifecycle.close(db, res.id, "deleted", now, closing)

    acct = db.get(Account, account.id)
    if acct is not None:
        acct.last_scan_at = now
        if not acct.aws_account_id:
            acct.aws_account_id = next((parse_arn(a)["account"] for a in seen if parse_arn(a)["account"]), None)
    db.flush()
    st["superseded"] = sum(evaluation.prune_stale_proposals(db, account.id).values())
    db.commit()
    if progress:
        progress.account_done(account.id, st, examples)


FIX_ATTRIBUTION_DAYS = 90  # CloudTrail LookupEvents history


def _fixes_to_attribute(db: Session, new: list, account_ids: list[str]) -> list[tuple[str, str]]:
    """`fixed` events that closed a regression and still have no author: this scan's first, then older ones (a capped
    or failed lookup is retried at the next scans)."""
    closing = aliased(ResourceEvent)
    q = db.query(closing.id, closing.resource_id).join(ResourceEvent, ResourceEvent.closed_by_event_id == closing.id) \
        .join(Resource, Resource.id == closing.resource_id) \
        .filter(ResourceEvent.kind == "regression", ResourceEvent.close_cause == "fixed", closing.kind == "fixed",
                closing.tool.is_(None), ~closing.detail_json.like('%"attribution"%'),
                closing.at >= utcnow() - timedelta(days=FIX_ATTRIBUTION_DAYS), Resource.account_id.in_(account_ids))
    seen = {e for e, _ in new}
    older = []
    for e, r in q.order_by(closing.at.desc()).all():
        if e not in seen:
            seen.add(e)
            older.append((e, r))
    return list(new) + older


def _attribute_regressions(db: Session, regressions: list, limit: int, max_parallel: int = 4, progress=None,
                           scan: ScanRun | None = None, fixes: bool = False) -> None:
    """CloudTrail lookups run in parallel across accounts (sequential within one account: LookupEvents is throttled).
    fixes=True: the items are `fixed` events that closed a regression (who corrected it, not who broke it)."""
    by_account: dict[str, list[tuple[str, str, str, str, str]]] = {}
    accounts: dict[str, Account] = {}
    for event_id, resource_id in regressions[:limit]:
        res = db.get(Resource, resource_id)
        if res is None or res.account_id is None:
            continue
        if res.account_id not in accounts:
            account = db.get(Account, res.account_id)
            if account is None:
                continue
            db.expunge(account)
            accounts[res.account_id] = account
        by_account.setdefault(res.account_id, []).append((event_id, resource_id, res.region, res.arn, res.resource_id))
    if not by_account:
        return

    def lookup_account(account: Account, items: list) -> list[tuple[str, str, dict]]:
        out = []
        try:
            session = get_cached_session(account)
        except Exception as e:  # noqa: BLE001
            log.info("Attribution skipped for account %s: %s", account.name, e)
            return out
        for event_id, resource_id, region, arn, rid in items:
            try:
                out.append((event_id, resource_id, attribution.lookup(session, account, region, arn, rid)))
            except Exception as e:  # noqa: BLE001
                log.info("Attribution failed for %s: %s", arn, e)
        return out

    with ThreadPoolExecutor(max_workers=max(1, min(len(by_account), max_parallel, 16)), thread_name_prefix="attrib") as pool:
        futures = [pool.submit(lookup_account, accounts[a], items) for a, items in by_account.items()]
        total = sum(len(items) for items in by_account.values())
        done = found = 0
        for fut in as_completed(futures):
            for event_id, resource_id, info in fut.result():
                ev, res = db.get(ResourceEvent, event_id), db.get(Resource, resource_id)
                if ev and res:
                    culprit = attribution.explain_fix(info) if fixes else attribution.explain(ev.detail, info)
                else:
                    culprit = None
                done += 1
                if culprit:
                    found += 1
                    ev.actor = culprit.get("actor")
                    ev.tool = culprit.get("tool")
                    ev.actor_source = "cloudtrail"
                    ev.detail_json = json.dumps(ev.detail | {"attribution": culprit})
                    if not fixes:
                        res.last_actor = ev.actor
                        res.last_actor_tool = ev.tool
                elif fixes and ev is not None and not info.get("error"):
                    ev.detail_json = json.dumps(ev.detail | {"attribution": "not_found"})  # looked up: not retried
                if progress:
                    progress.attribution(done, total, found, {
                        "resource": res.name if res else None, "resource_id": resource_id, "actor": culprit.get("actor"),
                        "tool": culprit.get("tool"), "dimension": (ev.detail.get("new_violations") or [None])[0],
                    } if culprit else None)
            db.commit()
            if progress and scan is not None:
                progress.flush(db, scan)


# ── Orchestration ──────────────────────────────────────────────────────────

def start_scan(db: Session, account_ids: list[str] | None, trigger: str, actor: str | None) -> ScanRun:
    with _SCAN_START_LOCK:
        running = db.query(ScanRun).filter(ScanRun.status == "running").order_by(ScanRun.started_at.desc()).first()
        if running and aware(running.started_at) > utcnow() - STALE_RUNNING_AFTER:
            raise ScanBusy(running.id)
        scan = ScanRun(id=str(uuid.uuid4()), trigger=trigger, triggered_by=actor,
                       account_ids_json=json.dumps(account_ids or []))
        db.add(scan)
        db.commit()
    threading.Thread(target=run_scan, args=(scan.id,), name=f"scan-{scan.id[:8]}", daemon=True).start()
    return scan


def run_scan(scan_id: str) -> None:
    db = SessionLocal()
    progress = None
    try:
        scan = db.get(ScanRun, scan_id)
        settings = get_platform_settings(db)
        tax = load_taxonomy(db)
        scan.taxonomy_version = tax.version
        wanted = json.loads(scan.account_ids_json or "[]")
        q = db.query(Account).filter(Account.enabled.is_(True))
        if wanted:
            q = q.filter(Account.id.in_(wanted))
        accounts = q.all()
        for a in accounts:
            db.expunge(a)

        agg = {"total": 0, "compliant": 0, "score_sum": 0, "discovered": 0, "fixed": 0,
               "by_account": {}, "by_service": {}, "by_dimension": {}, "by_slice": {}, "excluded": {}}
        regressions: list = []
        errors: list = []
        progress = ScanProgress(scan, accounts, settings.config_relationships, load_history(db, [a.id for a in accounts]))
        progress.phase("prepare", "done")
        progress.phase("collect", "running")
        progress.flush(db, scan, force=True)
        known_gone: dict[str, set[str]] = defaultdict(set)  # already confirmed: never checked again
        for acc_id, arn in db.query(Resource.account_id, Resource.arn).filter(
                Resource.gone_reason.isnot(None), Resource.account_id.in_([a.id for a in accounts])):
            known_gone[acc_id].add(arn)

        with ThreadPoolExecutor(max_workers=max(1, min(settings.max_parallel_accounts, 16))) as pool:
            futures = {pool.submit(_collect_account, a, settings.config_relationships, progress, known_gone[a.id]): a
                       for a in accounts}
            pending = set(futures)
            while pending:
                # Wake up regularly so the Scan Center sees page-level progress during long collections.
                finished, pending = wait(pending, timeout=FLUSH_EVERY_S, return_when=FIRST_COMPLETED)
                if not pending:
                    progress.phase("collect", "done")
                for fut in finished:
                    account = futures[fut]
                    collected = fut.result()
                    errors.extend(collected["errors"])
                    if collected["regions"]:
                        progress.phase("persist", "running")
                        with account_lock(account.id):
                            _persist_account(db, scan, tax, settings, account, collected, agg, regressions, progress)
                progress.flush(db, scan)
        progress.phase("collect", "done")
        progress.phase("persist", "done")

        fixes = _fixes_to_attribute(db, agg.get("fix_closures", []), [a.id for a in accounts])
        if settings.attribution_enabled and (regressions or fixes):
            progress.phase("attribute", "running")
            progress.flush(db, scan, force=True)
            limit = settings.attribution_max_per_scan
            if regressions:
                _attribute_regressions(db, regressions, limit, settings.max_parallel_accounts, progress, scan)
            budget = max(0, limit - min(len(regressions), limit))  # new regressions first, then who corrected
            if fixes and budget:
                _attribute_regressions(db, fixes, budget, settings.max_parallel_accounts, fixes=True)
            progress.phase("attribute", "done")
        else:
            progress.phase("attribute", "skipped")
        progress.phase("finalize", "running")
        progress.flush(db, scan, force=True)

        for stats in agg["by_account"].values():
            stats["score"] = round(stats.pop("score_sum") / stats["total"], 1) if stats["total"] else 100.0
        scan.total = agg["total"]
        scan.compliant = agg["compliant"]
        scan.non_compliant = agg["total"] - agg["compliant"]
        scan.score = round(agg["score_sum"] / agg["total"], 1) if agg["total"] else 100.0
        scan.regressions = len(regressions)
        scan.fixed = agg["fixed"]
        scan.discovered = agg["discovered"]
        scan.by_account_json = json.dumps(agg["by_account"])
        scan.by_service_json = json.dumps(agg["by_service"])
        scan.by_slice_json = json.dumps({k: [t, c, round(s, 1), *rest] for k, (t, c, s, *rest) in agg["by_slice"].items()})
        scan.by_dimension_json = json.dumps(agg["by_dimension"])
        scan.excluded_json = json.dumps(agg["excluded"])
        scan.errors_json = json.dumps(errors[:200])
        failed_accounts = {e["account"] for e in errors if e.get("region") is None}
        scan.status = "failed" if accounts and len(failed_accounts) == len(accounts) else ("partial" if errors else "success")
        scan.finished_at = utcnow()
        progress.phase("finalize", "done")
        progress.finished(scan.status, scan.score, scan.total)
        progress.flush(db, scan, force=True, status=scan.status)
        db.commit()
        value_stats.invalidate_index()

        if regressions:
            notify.notify(db, "regression", f"Tagrail: {len(regressions)} tag regression(s)",
                          f"Scan {scan.id[:8]} — compliance {scan.score}% on {scan.total} resources.",
                          {"scan_id": scan.id, "regressions": len(regressions)})
        notify.notify(db, "scan_completed", "Tagrail scan completed",
                      f"{scan.total} resources, {scan.non_compliant} non-compliant, score {scan.score}%.",
                      {"scan_id": scan.id})
    except Exception as e:  # noqa: BLE001
        log.exception("Scan %s failed", scan_id)
        db.rollback()
        scan = db.get(ScanRun, scan_id)
        if scan:
            scan.status = "failed"
            scan.errors_json = json.dumps([{"account": None, "region": None, "error": str(e)[:500]}])
            scan.finished_at = utcnow()
            if progress is not None:
                snap = progress.snapshot("failed")
                snap["errors"].append({"cause": "Other", "account": None, "region": None, "message": str(e)[:300]})
                scan.progress_json = json.dumps(snap)
            db.commit()
    finally:
        db.close()


def recover_interrupted(db: Session) -> int:
    """Fail runs left 'running' by a previous process (call once, on the scheduler replica)."""
    from ..models.agent import AgentRun
    from ..models.remediation import Job

    now = utcnow()
    err = json.dumps([{"account": None, "region": None, "error": "Interrupted by a server restart."}])
    n = db.query(ScanRun).filter(ScanRun.status == "running").update(
        {"status": "failed", "finished_at": now, "errors_json": err}, synchronize_session=False)
    n += db.query(AgentRun).filter(AgentRun.status == "running").update(
        {"status": "failed", "finished_at": now, "summary": "Interrupted by a server restart."}, synchronize_session=False)
    n += db.query(Job).filter(Job.status == "running").update(
        {"status": "failed", "finished_at": now, "message": "Interrupted by a server restart."}, synchronize_session=False)
    db.commit()
    return n


def purge_old_data(db: Session) -> dict:
    settings = get_platform_settings(db)
    cutoff = utcnow() - timedelta(days=max(7, settings.retention_days))
    stats = {
        "scans": db.query(ScanRun).filter(ScanRun.started_at < cutoff).delete(synchronize_session=False),
        # Open regressions are kept whatever their age: they are the to-do list, not history.
        "events": db.query(ResourceEvent).filter(ResourceEvent.at < cutoff, ~((ResourceEvent.kind == "regression") &
                                                                             ResourceEvent.closed_at.is_(None)))
        .delete(synchronize_session=False),
        "resources": db.query(Resource).filter(Resource.deleted_at.isnot(None), Resource.deleted_at < cutoff)
        .delete(synchronize_session=False),
        "value_imports": value_imports.purge(db, cutoff, utcnow() - timedelta(days=value_imports.DRAFT_IDLE_DAYS)),
    }
    db.commit()
    return stats
