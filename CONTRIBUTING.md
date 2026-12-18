# Contributing to Tagrail

Thanks for your interest! Bug reports, ideas, documentation and code are all welcome.

## Before you start

- **Bugs and ideas**: open an issue with the templates. For anything larger than a small fix, discuss the approach in
  an issue first, so the work is not wasted.
- **Security issues**: never in a public issue — see [SECURITY.md](SECURITY.md).
- **No real data**: never commit or paste account IDs, ARNs, tag values, credentials or screenshots of a real
  environment. Use placeholders such as `123456789012` and `acme-prod`.

## Development setup

Requirements: Python 3.12+, Node.js 22+, and optionally Docker.

```bash
# Backend — http://localhost:8000 (SQLite by default, docs at /api/docs)
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Frontend — http://localhost:5174 (proxies /api to the backend)
cd frontend
npm ci
npm run dev
```

Or run everything with `docker compose up --build -d` (console on http://localhost:3080).

## Checks to run before a pull request

```bash
# From the repository root
python -m pytest backend/tests -q -p no:cacheprovider

# Frontend
cd frontend && npx tsc -b && npm run lint && npm run build
```

The test suite runs on SQLite by default. To run it on PostgreSQL:

```bash
docker run -d --rm --name tagrail-pg-test -e POSTGRES_USER=tagrail -e POSTGRES_PASSWORD=test \
  -e POSTGRES_DB=tagrail_test -p 127.0.0.1:55432:5432 postgres:16-alpine
TAGRAIL_TEST_DATABASE_URL=postgresql+psycopg2://tagrail:test@127.0.0.1:55432/tagrail_test \
  python -m pytest backend/tests -q -p no:cacheprovider
```

The database name must end with `_test`: its schema is reset at the start of the run.

**Tests never call AWS.** AWS clients are stubbed; keep it that way.

## Conventions

The map of the code is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Key rules:

- **Pure domain logic** (tag evaluation) lives in `backend/app/services/rules_engine.py`, without I/O.
- **Mutating endpoints** require an RBAC permission (`core/rbac.py`, `require_permission`) and an audit record
  (`services/audit.py::record()`).
- **Tags are written to AWS only through `services/tagger.py`**, which stores before/after for rollback.
- **Secrets** stored in the database are encrypted (`core/security.py`). Outbound HTTP goes through
  `services/net_guard.py` (SSRF protection).
- **No business data in code**: everything business-specific comes from the taxonomy tables.
- **Schema changes**: edit the model, then run `python -m app.migrate revision -m "…"` from `backend/`, review the
  generated file in `app/migrations/versions/` and commit it. Migrations run automatically at startup;
  `tests/test_migrations.py` fails if one is missing.
- **Both databases**: code must work on SQLite and PostgreSQL (`ilike` for user searches, `VARCHAR(n)` is enforced on
  PostgreSQL, `func.date()` returns a `date` there, sessions are UTC).
- **UI strings** go through `t('…')` and must exist in both `frontend/src/i18n/fr.ts` and `en.ts` (keys are typed
  from `fr.ts`).
- **Frontend**: Tailwind + lucide-react, no heavy UI dependency. Respect the React Compiler lint rules (no synchronous
  `setState` in `useEffect`, no ref reads during render).
- **Comments**: short, only when the code cannot say it.

## Commit sign-off (DCO)

Every commit must be signed off, certifying that you wrote the change or have the right to submit it under the
project license ([Developer Certificate of Origin](https://developercertificate.org/)):

```bash
git commit -s -m "Explain regressions per account"
```

## License of contributions

Tagrail is distributed under the [FSL-1.1-ALv2](LICENSE.md). By contributing, you agree that your contributions are
licensed under the same terms, including the conversion to the Apache License 2.0 two years after each release.

## Code of conduct

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md). By participating, you agree to uphold it.
