## What and why

<!-- What does this change do, and which problem does it solve? Link the issue: Closes #… -->

## How it was tested

<!-- Tests added or updated, manual checks in the console (screenshots welcome, demo data only). -->

## Checklist

- [ ] `python -m pytest backend/tests -q` passes
- [ ] `cd frontend && npx tsc -b && npm run lint && npm run build` passes
- [ ] Schema change → Alembic migration added (`python -m app.migrate revision -m "…"`)
- [ ] New UI strings exist in both `frontend/src/i18n/en.ts` and `fr.ts`
- [ ] Mutating endpoint → RBAC permission + audit record
- [ ] No account IDs, ARNs, credentials or real tag data in code, tests or screenshots
- [ ] Commits are signed off (`git commit -s`, see CONTRIBUTING.md)
