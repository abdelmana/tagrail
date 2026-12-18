<div align="center">

<img src="frontend/public/favicon.svg" alt="Tagrail" width="72" height="72" />

# Tagrail

**Guardrails for your AWS tags.**
Describe your tagging standard once. Tagrail scans every account, finds every drift, tells you who caused it,
and fixes it — with you, or on its own within the limits you set.

[![CI](https://github.com/abdelmana/tagrail/actions/workflows/ci.yml/badge.svg)](https://github.com/abdelmana/tagrail/actions/workflows/ci.yml)
[![License: FSL-1.1-ALv2](https://img.shields.io/badge/license-FSL--1.1--ALv2-blue)](LICENSE.md)
![Python](https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/react-19-61DAFB?logo=react&logoColor=black)
![PostgreSQL](https://img.shields.io/badge/postgresql-16-4169E1?logo=postgresql&logoColor=white)
![Amazon Bedrock](https://img.shields.io/badge/AI-Amazon%20Bedrock-FF9900?logo=amazonaws&logoColor=white)

[Features](#features) · [Quick start](#quick-start) · [Connect AWS](#connect-an-aws-account) ·
[Deploy](#deploy-to-production) · [Architecture](docs/ARCHITECTURE.md) · [Contributing](CONTRIBUTING.md)

</div>

---

## Why Tagrail?

Tags drive cost allocation, ownership, security scoping and automation on AWS. In practice they drift:
a console click drops the `Owner` tag, a Terraform module writes `env=Prod` instead of `Environment=prod`,
a new account never gets tagged at all. Native tools (Tag Policies, Config rules) tell you *that* something is
wrong, rarely *who* broke it, and never fix it safely.

Tagrail closes the loop:

| | |
|---|---|
| **Define** | A data-driven taxonomy: dimensions, allowed values, aliases, hierarchies and cross-tag rules. Nothing is hard-coded. |
| **Detect** | Multi-account, multi-region scans with a severity-weighted compliance score and trends. |
| **Explain** | Every regression is attributed through CloudTrail: who, when, and with which tool (console, Terraform, CLI, SDK…). |
| **Fix** | Deterministic fixes first, then neighbour inference, then AI — always with a before/after diff and one-click rollback. |
| **Automate** | Scheduled agents that observe, propose or apply on their own, with budgets, confidence thresholds and protected keys. |

<!--
Screenshots: add images under docs/images/ (demo data only) and uncomment.
<p align="center"><img src="docs/images/dashboard.png" alt="Compliance dashboard" width="900" /></p>
-->

## Features

**Taxonomy studio**
- Dimensions with types (enum, email, regex, URL, date, number, free text), case policy, aliases, defaults and per-resource-type scope.
- Parent / child hierarchies (e.g. `BusinessUnit → Application`) and cross-tag rules (`requires`, `equals`,
  `forbidden_value`, conditional values).
- JSON / CSV import, ready-made templates, HTTP(S) connectors to a CMDB or any API — synced values always land in a
  reviewed draft, never written blindly.

**Continuous detection**
- Inventory through the Resource Groups Tagging API or AWS Config, across accounts and regions.
- Compliance score weighted by severity, per account / service / resource type, with daily trends.
- Fleet-wide state that stays correct when only some accounts are rescanned.
- Ghost-resource detection: entries still returned by the Tagging API but deleted according to AWS Config are
  removed from the score.
- Exclusions and time-boxed waivers with review dates, plus automatic waivers on resources AWS refuses to tag.

**Regression forensics**
- Each resource that becomes non-compliant opens a *regression* that stays open until it is fixed or gone.
- CloudTrail attribution of who broke it — and who fixed it.
- *Compare* view: a waterfall that explains a change in the compliance rate (new resources, deletions, regressions,
  fixes, waivers, taxonomy changes…), down to each resource.

**Remediation with guardrails**
- Suggestion pipeline: **rules → skills → neighbouring resources → LLM (Amazon Bedrock)**, validated against the
  taxonomy before anything is proposed.
- Before/after snapshot of every write, conflict detection, optional four-eyes approval, mass rollback by campaign.
- Per-account read-only switch, protected tag keys, AWS error analysis with ready-to-paste IAM / KMS fixes.

**Agents and copilot**
- Agents scheduled per scope with three autonomy levels: **Observe**, **Propose**, **Autopilot**.
- A streaming copilot that answers in plain language and prepares *plans* (tag, restore, waive) that a human validates.
- Live execution traces of every agent run.

**Reporting and operations**
- Executive Excel report (summary with sparklines, accounts, causes, missing tags, regressions, waivers…) and CSV.
- Slack, Microsoft Teams and generic webhook notifications.
- Bilingual UI (English / French), light and dark themes.

## Quick start

Requirements: Docker with Compose v2.24+, and AWS credentials in `~/.aws` (a profile or SSO session).

```bash
git clone https://github.com/abdelmana/tagrail.git
cd tagrail
docker compose up --build -d
```

- Console: <http://localhost:3080>
- API docs: <http://localhost:8000/api/docs>
- Default login: `admin@tagrail.local` / `ChangeMe123!` — change it right after signing in.

To set your own secrets, copy `backend/.env.example` to `backend/.env` and fill it in before starting.

Then, in the console:
1. **Taxonomy** → import a template or [`examples/taxonomy.json`](examples/taxonomy.json).
2. **Accounts** → add an account (local profile, access key or AssumeRole).
3. **Scan** → get your compliance score, top violations and regressions.

<details>
<summary><b>Run without Docker (development)</b></summary>

```bash
# Backend (SQLite by default) — http://localhost:8000
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Frontend — http://localhost:5174 (proxies /api to :8000)
cd frontend
npm ci
npm run dev
```

</details>

## Connect an AWS account

Tagrail reads accounts through one of three methods: a local AWS profile, an access key (stored encrypted), or
`sts:AssumeRole` into a role in each target account — the recommended setup for organisations.

### IAM permissions

**Read (scan and attribution)** — required:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "TagrailRead",
      "Effect": "Allow",
      "Action": [
        "tag:GetResources",
        "config:SelectResourceConfig",
        "config:ListDiscoveredResources",
        "cloudtrail:LookupEvents",
        "sts:GetCallerIdentity"
      ],
      "Resource": "*"
    }
  ]
}
```

**Write (remediation only)** — optional, grant it only on accounts where Tagrail may fix tags:

```json
{
  "Sid": "TagrailRemediate",
  "Effect": "Allow",
  "Action": ["tag:TagResources", "tag:UntagResources"],
  "Resource": "*"
}
```

`tag:TagResources` also requires the service-level tagging permission of each resource type you remediate
(for example `ec2:CreateTags`, `s3:PutBucketTagging`, `rds:AddTagsToResource`). Tagrail's *AWS errors* page
generates the exact missing statements from the failures it observes.

**AI (optional)** — on the account that hosts Amazon Bedrock:
`bedrock:InvokeModel`, `bedrock:InvokeModelWithResponseStream`, `bedrock:ListFoundationModels`,
`bedrock:ListInferenceProfiles`. The model, budgets and data masking are configured in **Settings → AI**.

## Configuration

All settings are environment variables (see [`backend/.env.example`](backend/.env.example)). The main ones:

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | `production` refuses to start with default secrets and hides `/api/docs`. |
| `DATABASE_URL` | `sqlite:///./tagrail.db` | SQLAlchemy URL. PostgreSQL 16 is recommended beyond evaluation. |
| `JWT_SECRET_KEY` | — | Session signing key, at least 32 characters. |
| `ENCRYPTION_KEY` | — | Fernet key encrypting secrets stored in the database. |
| `FIRST_ADMIN_EMAIL` / `FIRST_ADMIN_PASSWORD` | `admin@tagrail.local` / `ChangeMe123!` | First administrator, created only on an empty database. |
| `FRONTEND_URL` | `http://localhost:5173` | Public URL of the console (CORS, links in notifications). |
| `SCHEDULER_ENABLED` | `true` | Runs scans, agents and purges. Enable on exactly one replica. |
| `BEDROCK_REGION` / `BEDROCK_MODEL_ID` | `us-east-1` / Claude on Bedrock | Defaults for the AI features (overridable in the console). |
| `OUTBOUND_ALLOW_PRIVATE_NETWORKS` | `false` | Allow connectors and webhooks to reach private IP ranges. |
| `OIDC_*` / `LDAP_*` | disabled | Single sign-on (Okta, Entra ID, Keycloak, Google…) or LDAP; also configurable in the console. |

## Deploy to production

- **Docker Compose** works for a single host; set `APP_ENV=production` and real secrets in `backend/.env`.
- **Kubernetes / ECS**: the backend and frontend images run as non-root with a read-only root filesystem. Provide
  the settings above as environment variables (secrets from your secret store), an external PostgreSQL 16 database
  (e.g. Amazon RDS, `sslmode=verify-full` with the bundled RDS CA at `/app/certs/rds-global-bundle.pem`), and route
  all traffic to the frontend, which proxies `/api/` to the backend. Allow a 600 s idle timeout for AI streams (SSE).

The backend runs as **a single replica** (in-memory scheduler and locks); the frontend scales freely.

## Architecture

```mermaid
flowchart LR
  subgraph AWS["AWS accounts"]
    TAG["Tagging API / AWS Config"]
    CT["CloudTrail"]
    BR["Amazon Bedrock"]
  end
  UI["React console"] -->|/api| API["FastAPI backend"]
  API --> DB[("PostgreSQL")]
  API -->|scan| TAG
  API -->|attribution| CT
  API -->|suggestions, copilot| BR
  API -->|tagger: tag / untag + rollback| TAG
  SCH["Scheduler: scans, agents, connectors"] --> API
  API --> N["Slack / Teams / webhooks"]
```

| Layer | Stack |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, APScheduler, boto3, Strands Agents |
| AI | Amazon Bedrock (Converse API), deterministic rules engine and neighbour index first |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, ECharts |
| Data | PostgreSQL 16 (production), SQLite (development and tests) |

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Security

- Secrets encrypted at rest (Fernet) and never returned by the API.
- RBAC with five roles (super admin, admin, operator, auditor, viewer) and per-action permissions; OIDC SSO and LDAP.
- Immutable audit trail of every mutating action.
- Every tag write goes through a single module that stores before/after for rollback.
- Outbound HTTP protected against SSRF; AI inputs treated as untrusted and outputs validated against the taxonomy;
  sensitive tag values masked before they reach the model.

Found a vulnerability? Please follow [SECURITY.md](SECURITY.md) — do not open a public issue.

## Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup, conventions
and checks to run before opening a PR.

## License

Tagrail is licensed under the [Functional Source License, Version 1.1, ALv2 Future License](LICENSE.md)
(FSL-1.1-ALv2).

In short: you may use, modify and self-host Tagrail for any purpose — including inside your company and for
consulting work — **except** offering it as a competing commercial product or service. Two years after each release,
that release automatically becomes available under the **Apache License 2.0**. Learn more at
[fsl.software](https://fsl.software).

*AWS, Amazon Bedrock and related marks are trademarks of Amazon.com, Inc. or its affiliates. Tagrail is an
independent project, not affiliated with or endorsed by Amazon Web Services.*
