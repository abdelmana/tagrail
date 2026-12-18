"""Who / when / how: attribute tag changes and resource creation via CloudTrail LookupEvents."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import boto3

from ..models.account import Account
from .aws_service import TAGRAIL_UA, aws_client

log = logging.getLogger(__name__)

TAG_EVENT_HINTS = ("tag",)
CREATE_PREFIXES = ("Create", "Run", "Register", "Allocate", "Import", "Copy", "Launch", "Publish", "Restore")
LOOKBACK_DAYS = 90
MAX_PAGES = 5  # per name form: hourly taggers (Cloud Custodian…) otherwise push the real change out of the first page


def infer_tool(user_agent: str | None) -> str:
    ua = (user_agent or "").lower()
    if TAGRAIL_UA in ua:
        return "tagrail"
    for needle, tool in (
        ("terraform", "terraform"), ("cloudformation", "cloudformation"), ("aws-cdk", "cdk"),
        ("pulumi", "pulumi"), ("console.amazonaws.com", "console"), ("aws internal", "console"),
        ("signin.amazonaws.com", "console"), ("aws-cli", "cli"), ("boto3", "sdk"), ("botocore", "sdk"),
        ("aws-sdk", "sdk"),
    ):
        if needle in ua:
            return tool
    return "other" if ua else "unknown"


def principal_name(identity: dict) -> str:
    itype = identity.get("type", "")
    arn = identity.get("arn", "") or ""
    if itype == "AssumedRole":
        # arn:aws:sts::123:assumed-role/RoleName/session  →  session (role/RoleName)
        parts = arn.split("/")
        if len(parts) >= 3:
            return f"{parts[-1]} (role/{parts[-2]})"
    if itype == "IAMUser":
        return identity.get("userName") or arn.split("/")[-1]
    if itype == "Root":
        return "root"
    if itype == "AWSService":
        return identity.get("invokedBy", "aws-service")
    return arn or identity.get("principalId", "unknown")


def _parse(ev: dict) -> dict:
    try:
        raw = json.loads(ev.get("CloudTrailEvent") or "{}")
    except ValueError:
        raw = {}
    identity = raw.get("userIdentity", {})
    req = raw.get("requestParameters") or {}
    changed: list[str] = []
    for key in ("tags", "Tags", "tagSet", "tagKeys", "TagKeys", "tagsSet"):
        val = req.get(key)
        if isinstance(val, dict):
            items = val.get("items") or val.get("Tag") or val
            if isinstance(items, dict):
                changed.extend(items.keys())
            elif isinstance(items, list):
                changed.extend(str(i.get("key") or i.get("Key")) for i in items if isinstance(i, dict))
        elif isinstance(val, list):
            changed.extend(str(i.get("key") or i.get("Key")) if isinstance(i, dict) else str(i) for i in val)
    name = ev.get("EventName") or raw.get("eventName", "")
    at = ev.get("EventTime")
    is_tag_change = any(h in name.lower() for h in TAG_EVENT_HINTS)
    return {
        "event_id": ev.get("EventId") or raw.get("eventID"),
        "event_name": name,
        "event_time": at.isoformat() if isinstance(at, datetime) else str(at or raw.get("eventTime", "")),
        "actor": principal_name(identity),
        "actor_arn": identity.get("arn"),
        "tool": infer_tool(raw.get("userAgent")),
        "source_ip": raw.get("sourceIPAddress"),
        "changed_keys": sorted({k for k in changed if k and k != "None"}),
        "is_tag_change": is_tag_change,
        "is_creation": name.startswith(CREATE_PREFIXES) and not is_tag_change,
        "read_only": raw.get("readOnly", False),
    }


def lookup(
    session: boto3.Session,
    account: Account | None,
    region: str,
    arn: str,
    resource_id: str,
    since: datetime | None = None,
) -> dict:
    """Return {'last_tag_change', 'tag_changes', 'creator', 'events'} for a resource (best effort).
    Every name form is queried: tag APIs are often indexed under the ARN only, other calls under the short name."""
    client = aws_client(session, account, "cloudtrail", region or "us-east-1")
    start = since or datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    found: dict[str, dict] = {}
    for name in dict.fromkeys([resource_id, resource_id.split("/")[-1], arn]):
        if not name:
            continue
        token, pages = None, 0
        while pages < MAX_PAGES:
            kwargs = {"LookupAttributes": [{"AttributeKey": "ResourceName", "AttributeValue": name}],
                      "StartTime": start, "MaxResults": 50}
            if token:
                kwargs["NextToken"] = token
            try:
                resp = client.lookup_events(**kwargs)
            except Exception as e:  # noqa: BLE001
                log.info("CloudTrail lookup failed for %s: %s", name, e)
                return {"error": str(e), "events": []}
            pages += 1
            for raw in resp.get("Events", []):
                e = _parse(raw)
                if not e["read_only"]:
                    found.setdefault(e["event_id"] or f"{e['event_name']}|{e['event_time']}", e)
            token = resp.get("NextToken")
            if not token:
                break
    events = sorted(found.values(), key=lambda e: e["event_time"], reverse=True)
    tag_changes = [e for e in events if e["is_tag_change"]]
    creator = next((e for e in reversed(events) if e["is_creation"]), None)
    return {"last_tag_change": tag_changes[0] if tag_changes else None, "tag_changes": tag_changes[:20],
            "creator": creator, "events": events[:15]}


def _culprit(t: dict) -> dict:
    return {"actor": t["actor"], "tool": t["tool"], "event": t["event_name"], "at": t["event_time"],
            "changed_keys": t.get("changed_keys", [])}


def explain(regression_detail: dict, attribution: dict) -> dict:
    """Pick the most plausible culprit for a regression: the latest tag change that touched the regressed keys, else
    one whose keys are unknown. A change of other keys (a tagger updating its own marker) is never the culprit, nor
    the creator, except for a resource created non-compliant."""
    if regression_detail.get("reason") == "created_non_compliant" and attribution.get("creator"):
        c = attribution["creator"]
        return {"actor": c["actor"], "tool": c["tool"], "event": c["event_name"], "at": c["event_time"]}
    changes = attribution.get("tag_changes") or ([attribution["last_tag_change"]] if attribution.get("last_tag_change") else [])
    # The keys that broke compliance first: a tagger updating its own marker in the same window is not the culprit.
    tiers = [set(regression_detail.get("new_violations") or []) | set(regression_detail.get("reverted_keys") or []),
             set(regression_detail.get("removed_keys") or [])]
    t = next((c for keys in tiers if keys for c in changes if keys & set(c.get("changed_keys") or [])), None) \
        or next((c for c in changes if not c.get("changed_keys")), None)
    return _culprit(t) if t else {}


def explain_fix(attribution: dict) -> dict:
    """Who corrected the tags that closed a regression: the latest tag change (never the creator)."""
    t = attribution.get("last_tag_change")
    return _culprit(t) if t else {}
