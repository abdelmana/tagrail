"""Try Tagrail without any AWS account, on a fictitious company ("Acme").

    DATABASE_URL=sqlite:///./demo.db python scripts/demo_data.py seed    # fill an EMPTY database (30 days of history)
    DATABASE_URL=sqlite:///./demo.db python scripts/demo_data.py serve   # API on :8000; then cd frontend && npm run dev

Nothing is sent to AWS: scans read an in-memory fake estate, CloudTrail answers are made up and remediations write
into that fake estate. The history is replayed through the real scan, analysis and remediation code. `serve` keeps the
fake AWS inside the server, so scans, agent runs and remediations work live from the console, and the copilot runs on
a SIMULATED model (scripted wording, real tools and real plans). `seed` refuses a database that already has accounts;
`serve` refuses a database with non-demo accounts.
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

    def live_one_day(self) -> None:
        """New resources, deletions, regressions and owners fixing their own tags."""
        rnd = self.rnd
        arns = list(self.items)
        for _ in range(rnd.randint(4, 10)):
            self.create(rnd.choices(ACCOUNTS, weights=[3, 2, 4, 1, 3])[0])
        for arn in rnd.sample(arns, min(len(arns), rnd.randint(2, 5))):
            self.items.pop(arn, None)
        for arn in rnd.sample(list(self.items), rnd.randint(2, 6)):  # regressions
            self.items[arn]["tags"] = self.damage(self.items[arn]["tags"])
        core = ("Environment", "Owner", "Application", "CostCenter")
        for arn in rnd.sample(list(self.items), min(len(self.items), 60)):
            it = self.items[arn]
            good = self.good_tags(arn, it["app"], it["env"])
            if any(it["tags"].get(k) != v for k, v in good.items() if k in core) and rnd.random() < 0.12:
                it["tags"] = {**it["tags"], **{k: v for k, v in good.items() if k not in it["tags"] or k in core}}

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


def install_fake_aws(estate: Estate, rnd: random.Random, slow: bool = False) -> None:
    """Every AWS call of the scan, the attribution and the tag writes goes to the in-memory estate."""
    import time

    from app.services import tagger

    def collect(_session, account, region, report=None):
        items = [(arn, dict(it["tags"])) for arn, it in estate.items.items()
                 if it["account"] == account.aws_account_id and it["region"] == region]
        if slow:  # pages like the Tagging API, slow enough to follow the progress in the Scan Center
            for n in range(1, len(items) // 50 + 2):
                time.sleep(1.6)
                if report:
                    report(n, min(len(items), n * 50))
        return items

    def current_tags(_session, _account, _region, arn):
        return dict(estate.items[arn]["tags"]) if arn in estate.items else {}

    def apply(_session, _account, _region, arn, set_tags, remove_keys, current=None):
        if slow:
            time.sleep(0.6)
        if arn in estate.items:
            tags = {k: v for k, v in estate.items[arn]["tags"].items() if k not in remove_keys}
            estate.items[arn]["tags"] = {**tags, **set_tags}

    def trail(*a, **k):
        if slow:
            time.sleep(0.4)
        return _fake_trail(rnd, datetime.now(timezone.utc))(*a, **k)

    def session(_account):
        return object()

    scanner.get_cached_session = rs.get_cached_session = session
    scanner._collect_links = lambda *a, **k: {}
    scanner._collect_tagging_api = collect
    scanner.attribution.lookup = trail
    tagger.get_current_tags, tagger.apply = current_tags, apply
    from app.routers import inventory
    inventory.get_cached_session = session


def seed(args) -> None:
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
    install_fake_aws(estate, rnd)

    from app.ai import jobs as ai_jobs
    from app.config import get_settings
    from app.models.remediation import Proposal
    admin = get_settings().first_admin_email
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    for day in range(args.days, -1, -1):
        when = now - timedelta(days=day, hours=2)
        real_start = datetime.now(timezone.utc) - timedelta(seconds=1)
        scanner.utcnow = lambda when=when: when
        scanner.attribution.lookup = _fake_trail(rnd, when)
        if day != args.days:  # life of the estate since yesterday
            estate.live_one_day()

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
            if day > 1:  # the last campaign stays pending for review in the console
                props = [p.id for p in db.query(Proposal).filter(Proposal.status == "pending").limit(60)]
                rs.apply_many(db, props, admin, auto_approve=True)
        db.expire_all()
        _retime(db, real_start, when + timedelta(minutes=20))
        last = db.get(ScanRun, scan.id)
        print(f"{when:%Y-%m-%d}  {last.total:>5} resources  {last.score:>5.1f}%  regressions {last.regressions}")

    db.close()
    print("Done. Start the console with: python scripts/demo_data.py serve")


# ── Simulated AI (demo only) ───────────────────────────────────────────────

def _simulated_model():
    """A scripted stand-in for the LLM. It drives the REAL copilot loop: it picks real Tagrail tools from keywords,
    the tools run on the demo database (plans are really created) and the answer is written from their real results.
    Only the wording is scripted. Never used outside `demo_data.py serve`."""
    import asyncio

    from strands.models.model import Model

    def data(result: dict) -> dict:
        for c in result.get("content") or []:
            if isinstance(c, dict) and c.get("text"):
                try:
                    return json.loads(c["text"].removeprefix("<data>").removesuffix("</data>").replace("<\\/", "</"))
                except ValueError:
                    return {}
        return {}

    def choose(prompt: str) -> tuple[str, list[tuple[str, dict]]]:
        acc = next((a[0] for a in ACCOUNTS if a[0] in prompt), "")
        if any(w in prompt for w in ("restore", "revert", "undo")):
            return ("I'll prepare a restore of the open regressions.",
                    [("preview_restore_regressions", {"account": acc} if acc else {})])
        if any(w in prompt for w in ("fix", "missing", "correct")):
            keys = [k for k in ("Owner", "CostCenter", "Application", "Environment") if k.lower() in prompt]
            where = f" of {acc}" if acc else ""
            return (f"I'll prepare a fix of the non-compliant resources{where} from the taxonomy rules and their "
                    "neighbours.", [("preview_fix", {"account": acc, **({"keys": keys} if keys else {})})])
        return ("Let me check the compliance KPIs and who caused the regressions of the last 7 days.",
                [("compliance_overview", {}), ("attribution", {"days": 7})])

    def overview_answer(ov: dict, at: dict) -> str:
        k = ov.get("kpis", {})
        lines = [f"**Compliance is {k.get('compliance_rate')}%** — {k.get('compliant')} of {k.get('total')} resources "
                 f"(weighted score {k.get('score')}).", "",
                 f"Last 7 days: **{ov.get('regressions_7d')} regressions**, **{ov.get('fixed_7d')} fixes**, "
                 f"{ov.get('pending_proposals')} proposals waiting for review.", "",
                 "| Account | Resources | Rate |", "|---|---:|---:|"]
        lines += [f"| {a['name']} | {a['total']} | {a['rate']}% |" for a in ov.get("worst_accounts", [])[:3]]
        actors = at.get("actors") or []
        if actors:
            lines += ["", "**Who broke tags this week**"]
            lines += [f"- **{a['actor']}** — {a['count']} regression(s) via {', '.join(a.get('tools') or {})}"
                      for a in actors[:3]]
        tools_ = at.get("tools") or []
        if tools_:
            top, total = tools_[0], sum(t["count"] for t in tools_) or 1
            tip = {"console": "enforce Tag Policies / SCPs on console changes",
                   "terraform": "fix the modules' `default_tags`"}.get(top["tool"], "check the pipelines")
            lines += ["", f"Most regressions come through the **{top['tool']}** "
                          f"({round(100 * top['count'] / total)}%): {tip}."]
        top_v = ", ".join(f"{v['key']} ({v['count']})" for v in ov.get("top_violations", [])[:3])
        lines += ["", f"Most violated keys: {top_v}. Shall I prepare a fix for the worst account?"]
        return "\n".join(lines)

    def plan_answer(plan: dict) -> str:
        if plan.get("error"):
            return f"I could not prepare it: {plan['error']}. Try a narrower perimeter."
        groups = ", ".join(f"`{g['key']}` → {g.get('to') or 'removed'} ({g['count']})" for g in plan.get("groups", [])[:4])
        skipped = plan.get("skipped") if isinstance(plan.get("skipped"), dict) else {}
        why = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in skipped.items() if v)
        return (f"**{plan.get('title', 'Plan ready')}** — {plan.get('resources', 0)} resource(s), "
                f"{plan.get('changes', 0)} change(s){': ' + groups if groups else ''}."
                + (f" Skipped — {why}." if why else "")
                + "\n\nNothing has changed yet: validate or cancel in the card below.")

    class SimulatedModel(Model):
        def __init__(self):
            self.config = {"model_id": "simulated"}

        def update_config(self, **kw):
            self.config.update(kw)

        def get_config(self):
            return self.config

        async def structured_output(self, output_model, prompt, system_prompt=None, **kw):
            raise RuntimeError("Simulated model: this AI feature is not available in the demo.")
            yield  # an async generator, like the real models

        async def stream(self, messages, tool_specs=None, system_prompt=None, **kw):
            async def text(t: str):
                words = t.split(" ")
                for i in range(0, len(words), 3):
                    yield {"contentBlockDelta": {"delta": {"text": " ".join(words[i:i + 3]) + " "}}}
                    await asyncio.sleep(0.04)
                yield {"contentBlockStop": {}}

            yield {"messageStart": {"role": "assistant"}}
            last = messages[-1] if messages else {"content": []}
            blocks = [b for b in last.get("content", []) if isinstance(b, dict)]
            results = [b["toolResult"] for b in blocks if "toolResult" in b]
            if results:
                names = {b["toolUse"]["toolUseId"]: b["toolUse"]["name"] for b in messages[-2].get("content", [])
                         if isinstance(b, dict) and "toolUse" in b} if len(messages) > 1 else {}
                got = {names.get(r["toolUseId"], "?"): data(r) for r in results}
                body = (overview_answer(got["compliance_overview"], got.get("attribution", {}))
                        if "compliance_overview" in got else plan_answer(next(iter(got.values()), {})))
                async for ev in text(body):
                    yield ev
                stop = "end_turn"
            elif "compliance_overview" in {t["name"] for t in tool_specs or []}:
                prompt = " ".join(b.get("text", "") for b in blocks).lower().split("[screen context")[0]
                preface, calls = choose(prompt)
                async for ev in text(preface + "\n\n"):
                    yield ev
                for name, args in calls:
                    yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": f"sim-{uuid.uuid4().hex[:12]}",
                                                                        "name": name}}}}
                    yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(args)}}}}
                    yield {"contentBlockStop": {}}
                stop = "tool_use"
            else:
                async for ev in text("This feature needs a real model: the demo only simulates the copilot."):
                    yield ev
                stop = "end_turn"
            yield {"messageStop": {"stopReason": stop}}
            yield {"metadata": {"usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
                                "metrics": {"latencyMs": 1}}}

    return SimulatedModel()


def serve(args) -> None:
    """The API on the demo database with the fake AWS and the simulated copilot inside the server process: scans,
    agent runs, remediations and the copilot work live from the console."""
    import uvicorn

    from app.ai import llm
    from app.models.ai_config import AIConfig

    init_db()
    rnd = random.Random()
    db = SessionLocal()
    demo_ids = {a[1] for a in ACCOUNTS}
    accounts = {a.id: a.aws_account_id for a in db.query(Account)}
    if not accounts:
        sys.exit("Empty database: run `python scripts/demo_data.py seed` first.")
    if set(accounts.values()) - demo_ids:
        sys.exit("This database has non-demo accounts: `serve` only runs on a database created by `seed`.")
    estate = Estate(rnd)
    env_of = {acct: env for _n, acct, _r, _q, env in ACCOUNTS}
    for r in db.query(Resource).filter(Resource.deleted_at.is_(None)):
        tags = json.loads(r.tags_json or "{}")
        app_name = tags.get("Application") if tags.get("Application") in APPS else rnd.choice(APPS)
        estate.items[r.arn] = {"account": accounts.get(r.account_id), "region": r.region, "tags": tags,
                               "app": app_name, "env": env_of.get(accounts.get(r.account_id), "dev")}
    cfg = db.get(AIConfig, "default") or AIConfig(id="default")
    cfg.enabled, cfg.model_id = True, "simulated-demo-model"
    db.merge(cfg)
    db.commit()
    db.close()

    install_fake_aws(estate, rnd, slow=True)
    original = scanner.run_scan

    def run_scan(scan_id: str) -> None:
        estate.live_one_day()  # something happens between two scans
        original(scan_id)
    scanner.run_scan = run_scan
    model = _simulated_model()
    llm.build_model = lambda *a, **k: model
    print(f"Demo API on http://127.0.0.1:{args.port} — fake AWS and simulated copilot: nothing leaves this machine.")
    uvicorn.run(app.main.app, host="127.0.0.1", port=args.port, log_level="warning")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("seed", help="fill an empty database (default)")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--days", type=int, default=DAYS)
    v = sub.add_parser("serve", help="API on the demo database, with fake AWS and a simulated copilot")
    v.add_argument("--port", type=int, default=8000)
    args = p.parse_args()
    if args.cmd == "serve":
        serve(args)
    else:
        if args.cmd is None:
            args.seed, args.days = 7, DAYS
        seed(args)


if __name__ == "__main__":
    main()
