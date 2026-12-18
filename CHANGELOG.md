# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- `scripts/demo_data.py`: try Tagrail without AWS on a fictitious company. `seed` replays 30 days of history;
  `serve` runs the API with a fake AWS (live scans, agent runs, remediations) and a simulated copilot model.
- README screenshots, GIFs and demo videos (demo data only).

### Fixed
- ECharts warning on the donut chart (empty title / graphic options).

## [0.1.0] — 2026-12-18

First public release.

### Added
- Data-driven tag taxonomy: dimensions, values, aliases, hierarchies, cross-tag rules, JSON / CSV import, templates,
  HTTP(S) connectors feeding reviewed value drafts.
- Multi-account, multi-region scans (Tagging API or AWS Config), severity-weighted compliance score, trends and
  fleet-wide state; ghost resources confirmed deleted by AWS Config are left out of the score.
- Regression lifecycle with CloudTrail attribution of who broke and who fixed each resource.
- Compare view with a waterfall explaining every change of the compliance rate.
- Remediation pipeline (rules → skills → neighbours → Amazon Bedrock) with before/after diff, four-eyes approval,
  campaigns and mass rollback; AWS error analysis with IAM / KMS fix snippets.
- Scheduled agents (observe, propose, autopilot) and a streaming copilot producing human-validated plans.
- Exclusions, waivers with review dates and automatic waivers.
- Excel and CSV reports; Slack, Teams and webhook notifications.
- RBAC (5 roles), OIDC SSO and LDAP, audit trail, encrypted secrets.
- Docker Compose stack; non-root, read-only Docker images.

[0.1.0]: https://github.com/abdelmana/tagrail/releases/tag/v0.1.0
