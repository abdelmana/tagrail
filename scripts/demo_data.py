"""Fill an EMPTY Tagrail database with a fictitious company ("Acme") to try the console without any AWS account.

    DATABASE_URL=sqlite:///./demo.db python scripts/demo_data.py
    DATABASE_URL=sqlite:///./demo.db uvicorn app.main:app --app-dir backend --port 8000

Nothing is sent to AWS: the scans read an in-memory fake estate, CloudTrail answers are made up and the remediations
write into that fake estate. About 30 days of history are replayed through the real scan, analysis and remediation
code, so every page (trends, regressions, Compare, remediation history) has consistent data.
Refuses to run on a database that already has accounts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DATABASE_URL", "sqlite:///./demo.db")
os.environ["SCHEDULER_ENABLED"] = "false"

import app.main  # noqa: E402,F401  (configures the ORM mappers)
from app.database import SessionLocal, init_db  # noqa: E402
from app.models.account import Account  # noqa: E402
from app.models.inventory import Resource, ScanRun  # noqa: E402
from app.services import remediation_service as rs  # noqa: E402
from app.services import scanner  # noqa: E402
from app.services.rules_engine import apply_changes  # noqa: E402
from app.services.settings_service import get_platform_settings  # noqa: E402
from app.services.taxonomy_service import TEMPLATES, import_taxonomy  # noqa: E402

DAYS = 30
ACCOUNTS = [  # name, account id, regions, share of well-tagged resources, environment
    ("acme-prod", "111111111111", ["eu-west-1", "us-east-1"], 0.86, "prod"),
    ("acme-staging", "222222222222", ["eu-west-1"], 0.72, "staging"),
    ("acme-dev", "333333333333", ["eu-west-1"], 0.55, "dev"),
    ("acme-data", "444444444444", ["eu-west-1", "eu-central-1"], 0.78, "prod"),
    ("acme-sandbox", "555555555555", ["us-east-1"], 0.35, "sandbox"),
]
APPS = ["checkout", "payments", "catalog", "search", "identity", "orders", "notifications", "analytics", "data-lake",
        "ml-platform", "internal-tools"]
DATA_APPS = {"analytics", "data-lake", "ml-platform"}
PEOPLE = [("jane.doe", "terraform"), ("bob.martin", "console"), ("ci-deployer", "terraform"), ("alice.smith", "cli"),
          ("data-pipeline", "sdk"), ("li.wei", "console"), ("cfn-exec", "cloudformation")]
TYPES = [  # weight, builder(region, account, app, env, n) -> ARN
    (6, lambda r, a, app, env, n: f"arn:aws:ec2:{r}:{a}:instance/i-0{_hex(app, env, n, 16)}"),
    (5, lambda r, a, app, env, n: f"arn:aws:ec2:{r}:{a}:volume/vol-0{_hex(app, env, n, 16)}"),
    (3, lambda r, a, app, env, n: f"arn:aws:ec2:{r}:{a}:security-group/sg-0{_hex(app, env, n, 16)}"),
    (4, lambda r, a, app, env, n: f"arn:aws:s3:::acme-{app}-{env}-{_hex(app, env, n, 6)}"),
    (2, lambda r, a, app, env, n: f"arn:aws:rds:{r}:{a}:db:{app}-{env}-db-{n}"),
    (6, lambda r, a, app, env, n: f"arn:aws:lambda:{r}:{a}:function:{app}-{env}-handler-{n}"),
    (3, lambda r, a, app, env, n: f"arn:aws:dynamodb:{r}:{a}:table/{app}-{env}-table-{n}"),
    (3, lambda r, a, app, env, n: f"arn:aws:ecs:{r}:{a}:service/{env}-cluster/{app}-svc-{n}"),
    (2, lambda r, a, app, env, n: f"arn:aws:elasticloadbalancing:{r}:{a}:loadbalancer/app/{app}-{env}-{n}/{_hex(app, env, n, 16)}"),
    (5, lambda r, a, app, env, n: f"arn:aws:logs:{r}:{a}:log-group:/aws/lambda/{app}-{env}-handler-{n}"),
    (3, lambda r, a, app, env, n: f"arn:aws:sqs:{r}:{a}:{app}-{env}-queue-{n}"),
    (2, lambda r, a, app, env, n: f"arn:aws:sns:{r}:{a}:{app}-{env}-events-{n}"),
]
ENV_TYPOS = {"prod": ["prd", "Production", "PROD"], "staging": ["stg", "Staging"], "dev": ["Dev", "development"],
             "sandbox": ["sbx", "poc"]}


def _hex(*parts, n: int = 16) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:n]


class Estate:
    """The fake AWS: ARN → tags, per account and region."""

    def __init__(self, rnd: random.Random):
        self.rnd = rnd
        self.items: dict[str, dict] = {}  # arn → {"account", "region", "tags", "app", "env"}
        self.counter = 0

    def good_tags(self, arn: str, app: str, env: str) -> dict:
        tags = {"Environment": env, "Owner": f"team-{app}@acme.example", "Application": app,
                "CostCenter": f"CC-{1000 + APPS.index(app) * 10}"}
        if any(s in arn for s in (":s3:::", ":rds:", ":dynamodb:")):
            tags["DataClassification"] = self.rnd.choice(["internal", "confidential"] if app in DATA_APPS
                                                         else ["internal", "public"])
            if tags["DataClassification"] in ("confidential", "restricted"):
                tags["Compliance"] = self.rnd.choice(["gdpr", "pci"])
        if self.rnd.random() < 0.55:
            tags["ManagedBy"] = "terraform"
        elif self.rnd.random() < 0.2:
            tags["aws:cloudformation:stack-name"] = f"{app}-{env}"
        return tags

    def damage(self, tags: dict) -> dict:
        """One realistic defect: missing key, alias / wrong case, placeholder owner."""
        t = dict(tags)
        kind = self.rnd.choice(["missing_owner", "missing_cc", "env_typo", "placeholder", "missing_app", "missing_dc"])
        if kind == "missing_owner":
            t.pop("Owner", None)
        elif kind == "missing_cc":
            t.pop("CostCenter", None)
        elif kind == "env_typo" and t.get("Environment") in ENV_TYPOS:
            t["Environment"] = self.rnd.choice(ENV_TYPOS[t["Environment"]])
        elif kind == "placeholder":
            t["Owner"] = self.rnd.choice(["tbd", "TODO", "unknown"])
        elif kind == "missing_dc" and "DataClassification" in t:
            t.pop("DataClassification")
        else:
            t.pop("Application", None)
        return t

    def create(self, account: tuple, quality: float | None = None) -> str:
        name, acct, regions, q, env = account
        self.counter += 1
        app = self.rnd.choice(sorted(DATA_APPS) if name == "acme-data" else APPS)
        region = self.rnd.choice(regions)
        builder = self.rnd.choices([b for _, b in TYPES], weights=[w for w, _ in TYPES])[0]
        arn = builder(region, acct, app, env, self.counter)
        tags = self.good_tags(arn, app, env)
        if self.rnd.random() > (q if quality is None else quality):
            tags = self.damage(tags)
            if self.rnd.random() < 0.3:
                tags = self.damage(tags)
        self.items[arn] = {"account": acct, "region": region, "tags": tags, "app": app, "env": env}
        return arn


def _fake_trail(rnd: random.Random, when: datetime):
    def lookup(_session, _account, _region, _arn, _rid, since=None):
        actor, tool = rnd.choice(PEOPLE)
        change = {"actor": actor, "tool": tool, "event_name": rnd.choice(["UntagResource", "TagResource", "DeleteTags"]),
                  "event_time": (when - timedelta(hours=rnd.randint(1, 20))).isoformat(), "changed_keys": []}
        return {"last_tag_change": change, "tag_changes": [change], "creator": change, "events": [change]}
    return lookup


def _retime(db, real_start: datetime, when: datetime) -> None:
    """Rows written by code that reads the wall clock get the simulated instant (never future dates)."""
    from sqlalchemy import DateTime, update
    from app.database import Base

    until = datetime.now(timezone.utc) + timedelta(minutes=5)
    for table in Base.metadata.sorted_tables:
        for col in table.columns:
            if isinstance(col.type, DateTime):
                db.execute(update(table).where(col >= real_start, col <= until).values({col.name: when}))
    db.commit()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--days", type=int, default=DAYS)
    args = p.parse_args()
    rnd = random.Random(args.seed)

    init_db()
    db = SessionLocal()
    if db.query(Account).count():
        sys.exit("This database already has accounts: demo data is only written to an empty database.")

    # Taxonomy: the AWS baseline and Security templates shipped with Tagrail.
    tax = {"dimensions": TEMPLATES["aws-baseline"]["dimensions"] + TEMPLATES["security"]["dimensions"],
           "rules": TEMPLATES["aws-baseline"]["rules"] + TEMPLATES["security"]["rules"]}
    import_taxonomy(db, tax)

    accounts = {}
    for name, acct, regions, _q, env in ACCOUNTS:
        a = Account(id=str(uuid.uuid4()), name=name, aws_account_id=acct, type="assume_role",
                    role_arn=f"arn:aws:iam::{acct}:role/TagrailReadOnly", region=regions[0],
                    scan_regions=",".join(regions), environment_hint=env)
        db.add(a)
        accounts[acct] = a
    from app.models.agent import Agent
    db.add_all([
        Agent(name="Nightly watch", description="Scans every account and reports drift. Never changes anything.",
              mode="observe", schedule_cron="0 2 * * *", use_ai=False, engine="rules"),
        Agent(name="Owner & cost center fixer", description="Proposes Owner and CostCenter from sibling resources.",
              mode="propose", schedule_cron="0 6 * * 1-5", engine="neighbour", use_ai=False,
              target_keys_json=json.dumps(["Owner", "CostCenter"])),
        Agent(name="Dev autopilot", description="Applies high-confidence fixes on dev and sandbox, 50 changes per run max.",
              mode="autopilot", schedule_cron="30 6 * * *", min_confidence=0.95, max_changes_per_run=50,
              engine="neighbour", use_ai=False,
              account_ids_json=json.dumps([a.id for a in accounts.values() if a.name in ("acme-dev", "acme-sandbox")]),
              protected_keys_json=json.dumps(["CostCenter"])),
    ])
    settings = get_platform_settings(db)
    settings.config_relationships = False
    db.commit()

    estate = Estate(rnd)
    for acc in ACCOUNTS:
        for _ in range({"acme-prod": 260, "acme-staging": 130, "acme-dev": 150, "acme-data": 110, "acme-sandbox": 60}[acc[0]]):
            estate.create(acc)

    # Fake AWS for the real scan / remediation code.
    scanner.get_cached_session = lambda _account: object()
    scanner._collect_links = lambda *a, **k: {}
    scanner._collect_tagging_api = lambda _s, account, region, report=None: [
        (arn, dict(it["tags"])) for arn, it in estate.items.items()
        if it["account"] == account.aws_account_id and it["region"] == region]

    def execute(_db, res, changes, expected_before):
        current = dict(estate.items[res.arn]["tags"]) if res.arn in estate.items else {}
        after = apply_changes(current, changes)
        if res.arn in estate.items:
            estate.items[res.arn]["tags"] = after
        return current, after
    rs._execute = execute

    from app.ai import jobs as ai_jobs
    from app.config import get_settings
    admin = get_settings().first_admin_email
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    for day in range(args.days, -1, -1):
        when = now - timedelta(days=day, hours=2)
        real_start = datetime.now(timezone.utc) - timedelta(seconds=1)
        scanner.utcnow = lambda when=when: when
        scanner.attribution.lookup = _fake_trail(rnd, when)

        if day != args.days:  # life of the estate since yesterday
            arns = list(estate.items)
            for _ in range(rnd.randint(4, 10)):
                estate.create(rnd.choices(ACCOUNTS, weights=[3, 2, 4, 1, 3])[0])
            for arn in rnd.sample(arns, rnd.randint(2, 5)):
                estate.items.pop(arn, None)
            for arn in rnd.sample(list(estate.items), rnd.randint(2, 6)):  # regressions
                estate.items[arn]["tags"] = estate.damage(estate.items[arn]["tags"])
            for arn in rnd.sample(list(estate.items), 60):  # some owners fix their own tags
                it = estate.items[arn]
                good = estate.good_tags(arn, it["app"], it["env"])
                if any(it["tags"].get(k) != v for k, v in good.items() if k in ("Environment", "Owner", "Application",
                                                                                 "CostCenter")) and rnd.random() < 0.12:
                    it["tags"] = {**it["tags"], **{k: v for k, v in good.items() if k not in it["tags"] or
                                                   k in ("Environment", "Owner", "Application", "CostCenter")}}

        scan = ScanRun(id=str(uuid.uuid4()), status="running", trigger="schedule" if day else "manual",
                       started_at=when, account_ids_json="[]")
        db.add(scan)
        db.commit()
        scanner.run_scan(scan.id)
        db.expire_all()

        if day in (24, 17, 10, 4, 1):  # remediation campaigns by Tagrail (rules and neighbours, no AI)
            ids = [r.id for r in db.query(Resource.id).filter(Resource.compliant.is_(False), Resource.deleted_at.is_(None),
                                                               Resource.waived.is_(False))]
            sample = rnd.sample(ids, min(len(ids), 160))
            job = ai_jobs.new_job(db, {"ids": sample}, len(sample), False, 0, admin)
            ai_jobs.analyze(db, job.id, sample, False, "en", admin)
            from app.models.remediation import Proposal
            if day > 1:  # the last campaign stays pending for review in the console
                props = [p.id for p in db.query(Proposal).filter(Proposal.status == "pending").limit(60)]
                rs.apply_many(db, props, admin, auto_approve=True)
        db.expire_all()
        _retime(db, real_start, when + timedelta(minutes=20))
        last = db.get(ScanRun, scan.id)
        print(f"{when:%Y-%m-%d}  {last.total:>5} resources  {last.score:>5.1f}%  regressions {last.regressions}")

    db.close()
    print("Done. Sign in with the first administrator (FIRST_ADMIN_EMAIL / FIRST_ADMIN_PASSWORD).")


if __name__ == "__main__":
    main()
