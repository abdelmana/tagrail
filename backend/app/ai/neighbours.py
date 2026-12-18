"""
Stage 2 of the suggestion pipeline: weighted vote of "neighbour" resources (no LLM).

Neighbourhoods, from strongest to weakest evidence:
  linked   — resources this one is attached to (AWS Config relationships), e.g. volume → instance
  stack    — same CloudFormation stack (account + region)
  prefix3  — same first 3 name tokens in the account
  prefix2  — same first 2 name tokens in the account
Sharing only an account, a region and a service is not a neighbourhood (it says nothing about the owner or the app).
Only valid values (per the referential) are counted; aliases / case variants are normalized first.
"""
from __future__ import annotations

import json
import re
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..models.inventory import Resource
from ..services import value_stats
from ..services.rules_engine import Taxonomy, check_value

STACK_TAG = "aws:cloudformation:stack-name"
# System tags that carry no business meaning (the stack name is kept: it often spells the application).
RAW_SKIP = ("aws:cloudformation:stack-id", "aws:cloudformation:logical-id", "aws:autoscaling:", "aws:ec2launchtemplate:")
_SPLIT = re.compile(r"[-_./: ]+")

# level → (weight, minimum support, confidence cap)
LEVELS: dict[str, tuple[float, int, float]] = {
    "stack": (3.0, 2, 0.95),
    "prefix3": (2.5, 2, 0.9),
    "prefix2": (1.5, 3, 0.8),
}
MIN_CONFIDENCE = 0.5
NAME_CONFIDENCE = 0.8
# Neighbour votes only fill absent or placeholder values: an existing value carries resource-specific meaning.
VOTE_CODES = {"missing", "rule_requires", "empty_value"}

# Linked resources (AWS Config relationships): a child inherits the business tags of its owner.
# Target type → weight. Owners themselves (instances, functions, DBs…) never inherit from their children.
LINK_WEIGHTS: dict[str, float] = {
    "AWS::EC2::Instance": 0.9, "AWS::Lambda::Function": 0.9, "AWS::RDS::DBInstance": 0.9, "AWS::RDS::DBCluster": 0.9,
    "AWS::ElasticLoadBalancingV2::LoadBalancer": 0.85, "AWS::ElasticLoadBalancing::LoadBalancer": 0.85,
    "AWS::AutoScaling::AutoScalingGroup": 0.85, "AWS::ECS::Service": 0.85, "AWS::EKS::Cluster": 0.8,
    "AWS::EC2::Volume": 0.85, "AWS::DynamoDB::Table": 0.8, "AWS::S3::Bucket": 0.75, "AWS::ECS::Cluster": 0.75,
}
OWNER_TYPES = {"ec2:instance", "lambda:function", "rds:db", "rds:cluster", "elasticloadbalancing:loadbalancer",
               "autoscaling:autoscalinggroup", "ecs:service", "eks:cluster", "dynamodb:table", "s3:bucket"}
_LAMBDA_LOG = re.compile(r"^arn:aws:logs:([^:]*):(\d+):log-group:/aws/lambda/([^:]+)")


@dataclass
class Vote:
    value: str
    confidence: float
    evidence: list[dict]
    hints: list[tuple[str, float]]  # top candidates with score, given to the LLM when confidence is too low


def name_prefixes(name: str) -> tuple[str | None, str | None]:
    tokens = [t for t in _SPLIT.split((name or "").lower()) if t]
    p3 = "-".join(tokens[:3]) if len(tokens) >= 4 else None
    p2 = "-".join(tokens[:2]) if len(tokens) >= 3 else None
    return p3, p2


def groups_of(account_id: str | None, region: str, service: str, name: str, tags: dict) -> list[tuple[str, tuple, str]]:
    """(level, group key, human label) for one resource."""
    acct = account_id or ""
    out = []
    stack = tags.get(STACK_TAG)
    if stack:
        out.append(("stack", (acct, region, stack), stack))
    p3, p2 = name_prefixes(name)
    if p3:
        out.append(("prefix3", (acct, p3), p3))
    if p2:
        out.append(("prefix2", (acct, p2), p2))
    return out


def normalize(tax: Taxonomy, key_map: dict[str, str], tags: dict) -> dict[str, str]:
    """Canonical dimension key → valid (or deterministically fixed) value."""
    out: dict[str, str] = {}
    for k, v in tags.items():
        dim_key = key_map.get(k.lower())
        if not dim_key or dim_key in out and k != dim_key:
            continue
        dim = tax.dimension(dim_key)
        ok, _code, fix, _kind = check_value(dim, v or "", tax._empty)
        if ok:
            out[dim_key] = v.strip()
        elif fix is not None:
            out[dim_key] = fix
    return out


def key_map_of(tax: Taxonomy) -> dict[str, str]:
    m: dict[str, str] = {}
    for d in tax.dimensions:
        for k in (d.key, *d.aliases):
            m.setdefault(k.lower(), d.key)
    return m


class NeighbourIndex:
    def __init__(self, tax: Taxonomy):
        self.tax = tax
        self.key_map = key_map_of(tax)
        self.votes: dict[tuple, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
        self.by_arn: dict[str, tuple[str, dict[str, str]]] = {}  # arn → (name, valid canonical values)
        self.raw_by_arn: dict[str, dict[str, str]] = {}  # arn → every tag as on AWS, even invalid (clues for the LLM)

    def add(self, account_id, region, service, name, tags: dict, arn: str | None = None) -> None:
        if arn and tags:
            self.raw_by_arn[arn] = {k: v for k, v in tags.items() if not k.startswith(RAW_SKIP)}
        values = normalize(self.tax, self.key_map, tags)
        if not values:
            if arn and tags:
                self.by_arn[arn] = (name or arn.rsplit("/", 1)[-1], {})
            return
        if arn:
            self.by_arn[arn] = (name or arn.rsplit("/", 1)[-1], values)
        for level, gk, _label in groups_of(account_id, region, service, name, tags):
            bucket = self.votes[(level, gk)]
            for k, v in values.items():
                bucket[k][v] += 1

    def related(self, arn: str, links: list[dict], limit: int = 5) -> list[dict]:
        """Resources attached to this one (AWS Config relationships) with their valid tag values, for the LLM context."""
        targets = list(links)
        m = _LAMBDA_LOG.match(arn or "")
        if m:
            targets.append({"arn": f"arn:aws:lambda:{m[1]}:{m[2]}:function:{m[3]}", "rel": "Log group of",
                            "type": "AWS::Lambda::Function"})
        out = []
        for link in targets:
            arn_ = link.get("arn", "")
            found = self.by_arn.get(arn_)
            raw = self.raw_by_arn.get(arn_)
            if found or raw:
                out.append({"rel": link.get("rel", ""), "type": link.get("type", ""),
                            "name": found[0] if found else arn_.rsplit("/", 1)[-1], "tags": raw or {}})
            if len(out) >= limit:
                break
        return out

    def linked(self, arn: str, resource_type: str, links: list[dict], key: str) -> Vote | None:
        """Value inherited from the resources this one is attached to (AWS Config relationships)."""
        if resource_type in OWNER_TYPES:
            return None
        targets = list(links)
        m = _LAMBDA_LOG.match(arn or "")
        if m:
            targets.append({"arn": f"arn:aws:lambda:{m[1]}:{m[2]}:function:{m[3]}", "rel": "Log group of",
                            "type": "AWS::Lambda::Function"})
        scores: Counter = Counter()
        weights: dict[str, float] = {}
        evidence: dict[str, dict] = {}
        denom = 0.0
        for link in targets:
            w = LINK_WEIGHTS.get(link.get("type", ""))
            found = self.by_arn.get(link.get("arn", "")) if w else None
            if not found or key not in found[1]:
                continue
            value = found[1][key]
            scores[value] += w
            denom += w
            weights[value] = max(weights.get(value, 0.0), w)
            evidence.setdefault(value, {"level": "linked", "group": f"{link.get('rel', '')} {found[0]}".strip()[:120],
                                        "value": value, "count": 0, "total": 0})["count"] += 1
        if not scores:
            return None
        best, s = scores.most_common(1)[0]
        total = sum(e["count"] for e in evidence.values())
        ev = evidence[best] | {"total": total}
        return Vote(value=best, confidence=round((s / denom) * weights[best], 2), evidence=[ev],
                    hints=[(v, round(sc / denom, 2)) for v, sc in scores.most_common(3)])

    def name_values(self, name: str, key: str) -> dict[str, str]:
        """Referential values (canonical) spelled out in the resource name, e.g. 'orders-ppd-api' → {'ppd': 'PPD'}."""
        dim = self.tax.dimension(key)
        if dim is None or not dim.values:
            return {}
        found: dict[str, str] = {}
        for tok in _SPLIT.split((name or "").lower()):
            if len(tok) < 2:
                continue
            spec = dim._lower.get(tok) or dim._alias.get(tok)
            if spec:
                found[tok] = spec.value
        return found

    def vote(self, account_id, region, service, name, tags: dict, key: str) -> Vote | None:
        own = normalize(self.tax, self.key_map, tags).get(key)
        scores: Counter = Counter()
        denom = 0.0
        cap = 0.0
        evidence = []
        for level, gk, label in groups_of(account_id, region, service, name, tags):
            counts = self.votes.get((level, gk), {}).get(key)
            if not counts:
                continue
            counts = counts.copy()
            if own:  # exclude the resource itself
                counts[own] -= 1
                counts = +counts
            n = sum(counts.values())
            weight, min_support, level_cap = LEVELS[level]
            if n < min_support:
                continue
            w = weight * min(1.0, n / 5)
            denom += w
            cap = max(cap, level_cap)
            for v, c in counts.most_common(5):
                scores[v] += w * c / n
            top, top_n = counts.most_common(1)[0]
            evidence.append({"level": level, "group": label, "value": top, "count": top_n, "total": n})
        if not scores:
            return None
        ranked = [(v, round(s / denom, 2)) for v, s in scores.most_common(3)]
        best, agreement = ranked[0]
        return Vote(value=best, confidence=round(agreement * cap, 2),
                    evidence=[e for e in evidence if e["value"] == best][:3], hints=ranked)


_LOCK = threading.Lock()
_BUILD = threading.Lock()
_CACHE: dict = {"version": None, "index": None}


def get_index(db: Session, tax: Taxonomy) -> NeighbourIndex:
    """Built once per (inventory, taxonomy) version and shared by all requests."""
    version = (value_stats._version(db), tax.version)
    with _LOCK:
        if _CACHE["version"] == version:
            return _CACHE["index"]
    with _BUILD:
        with _LOCK:
            if _CACHE["version"] == version:
                return _CACHE["index"]
        index = NeighbourIndex(tax)
        rows = db.query(Resource.account_id, Resource.region, Resource.service, Resource.name, Resource.tags_json,
                        Resource.arn).filter(Resource.deleted_at.is_(None)).yield_per(2000)
        for account_id, region, service, name, raw, arn in rows:
            try:
                tags = json.loads(raw or "{}")
            except ValueError:
                continue
            index.add(account_id, region, service, name, tags, arn)
        with _LOCK:
            _CACHE.update(version=version, index=index)
        return index
