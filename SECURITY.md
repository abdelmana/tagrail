# Security policy

Tagrail holds AWS access and can write tags on your resources: security reports are taken seriously.

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

**Please do not open a public issue.** Report privately through GitHub: **Security → Report a vulnerability** on this repository
([private advisory form](https://github.com/abdelmana/tagrail/security/advisories/new)).

Include the affected version or commit, a description of the issue and its impact, and steps to reproduce. Never send
real credentials, account IDs or customer data.

You will receive an acknowledgement within 5 working days. Once the issue is confirmed, a fix is prepared and released,
then a public advisory credits the reporter (unless you prefer to stay anonymous).

## Scope

In scope: the backend API, the console, and the Docker images.
Particularly relevant: authentication and RBAC bypass, tag writes outside the remediation path, SSRF through
connectors or webhooks, secret disclosure, injection (SQL, CSV / formula, prompt injection leading to unintended
actions).

Out of scope: vulnerabilities requiring an already compromised administrator account or AWS credentials, findings on
deployments that ignore the production settings (`APP_ENV=production`, real secrets), and denial of service by volume.

## Hardening checklist for operators

- Run with `APP_ENV=production` and generated `JWT_SECRET_KEY` / `ENCRYPTION_KEY`.
- Change the first administrator password, then remove `FIRST_ADMIN_PASSWORD` from the environment.
- Keep the console on a private network (internal ALB, VPN) or behind SSO and a WAF.
- Give the scan role read-only permissions; grant tag-write permissions only on accounts meant to be remediated.
- Keep `OUTBOUND_ALLOW_PRIVATE_NETWORKS=false` unless connectors must reach private endpoints.
