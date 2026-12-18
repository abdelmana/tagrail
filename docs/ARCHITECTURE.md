# Architecture

A map of the code, its conventions and known pitfalls. Read the section you need.

## 1. Business flow

```
AWS accounts ──scan──▶ Inventory (tw_resources) ──taxonomy evaluation──▶ violations / score
     ▲                     │                                          │
     │                     ├─ CloudTrail: regression attribution       │
     │                     ▼                                          ▼
  tagger.apply ◀── proposals (tw_proposals) ◀── suggestion engine: rules → skills → neighbours → Bedrock AI
     │                     ▲
     └── rollback          └── agents (scheduled, observe / propose / autopilot) and copilot (validated plans)
```

## 2. Backend (`backend/app`)

| Area | Files | Role |
|---|---|---|
| Entry | `main.py`, `config.py`, `database.py`, `scheduler.py`, `seed.py` | FastAPI app, settings, `init_db` → `migrate.run_migrations()` (Alembic, `app/migrations/`, applied at every start), APScheduler (agents, daily scan, purge) |
| Security | `core/rbac.py`, `core/auth_deps.py`, `core/security.py`, `core/idp.py` | Permissions and roles, JWT, Fernet, OIDC / LDAP |
| Models | `models/*.py` | `tw_*` tables: inventory, taxonomy, proposals / jobs, agents / runs / skills, AI (jobs, usage, traces, copilot plans), settings, audit, users |
| Routers | `routers/*.py` | `/api/inventory`, `/api/scans`, `/api/taxonomy`, `/api/remediation`, `/api/jobs`, `/api/agents`, `/api/ai`, `/api/reports`, `/api/audit`, `/api/settings`, `/api/accounts`, `/api/users`, `/api/auth` |
| Pure domain | `services/rules_engine.py`, `services/skills.py` | Tag evaluation (no I/O), business skills DSL |
| Scan | `services/scanner.py`, `scan_progress.py`, `aws_service.py`, `attribution.py`, `iac.py` | Collection (Tagging API / AWS Config), exclusions, persistence and diff (regressions), live progress, cached boto3 sessions, IaC detection |
| Fleet state | `services/fleet_state.py`, `scan_compare.py` | State at time T = latest scan of each active account; Compare view and its rate-change waterfall |
| Regression lifecycle | `services/regression_lifecycle.py`, `regression_report.py` | A regression stays open until the resource is compliant again or deleted |
| Event state | `services/resource_state.py` | Before / after state stamped on every event that changes what a scan counts |
| Remediation | `services/remediation_service.py`, `tagger.py`, `apply_campaign.py`, `apply_errors.py`, `aws_errors.py`, `evaluation.py` | Proposals, approval, AWS writes, rollback, error classification and fix snippets, automatic waivers on permanent failures |
| AI | `ai/engine.py`, `ai/neighbours.py`, `ai/digest.py`, `ai/jobs.py`, `ai/llm.py`, `ai/redact.py` | Suggestion pipeline (rules → skills → neighbours → LLM + repair), neighbour index, model context, analysis jobs, token budget, masking |
| Agents | `services/agent_service.py`, `agent_room.py`, `skill_service.py`, `ai/skill_compiler.py` | Agent run (scan → analyse → propose → autopilot → report), agent room, skills |
| Traces | `ai/trace.py`, `services/trace_service.py` | Real execution spans (`tw_trace_spans`) and their API |
| Copilot | `ai/copilot.py`, `ai/tools.py`, `services/copilot_plans.py` | Streaming Strands chat; read tools plus `preview_*` tools that create plans validated by a human |
| Reports | `services/report_service.py`, `xlsx_report.py`, `out_of_scope.py`, `waivers.py`, `value_stats.py` | KPIs, trends, Excel export, out of scope, waivers, value statistics |
| Misc | `services/notify.py`, `net_guard.py`, `connector_service.py`, `value_import/`, `audit.py`, `jobs.py`, `settings_service.py`, `taxonomy_service.py` | Notifications, SSRF guard, taxonomy connectors and value imports, audit, background jobs |

## 3. Frontend (`frontend/src`)

| Area | Files |
|---|---|
| Shell | `App.tsx` (lazy routes), `components/shell/*` (AppShell, navigation, command palette, CopilotPanel + PlanCard, AgentDock) |
| API | `lib/api.ts` (types and client; `qs()` handles arrays), `lib/useUrlFilters.ts` (filters kept in the URL) |
| UI | `components/ui/*` (Button, Card, Field, Modal / Drawer, Popover, Tabs, States…), `components/filters/*`, `components/charts/*` |
| Pages | `pages/CommandCenterPage`, `InventoryPage`, `TaxonomyPage`, `RemediationPage`, `AgentsPage`, `AgentRoomPage`, `InsightsPage`, `AccountsPage`, `SettingsPage` and their sub-folders |
| i18n | `i18n/fr.ts` (source of the key types), `i18n/en.ts` (same structure, required) |

## 4. Key design rules

- **Single write path to AWS**: `services/tagger.py` stores before / after tags so any change can be rolled back.
- **Data-driven**: no customer-specific value in code; dimensions, values and rules come from `tw_dimensions`,
  `tw_dimension_values` and `tw_rules`.
- **Deterministic first**: rules, skills and neighbour inference run before the LLM; LLM output is validated against
  the taxonomy and never overwrites a valid value.
- **Human in the loop by default**: connector syncs open drafts, copilot actions are plans, autopilot is opt-in per
  agent and bounded by budgets, confidence thresholds and protected keys.
- **Single backend replica**: the scheduler, scan / agent locks and cancellations live in memory.

## 5. Known pitfalls

**Backend**
- `SessionLocal` has `autoflush` disabled: call `db.flush()` before reading back what you just added.
- A script or test that instantiates models outside the app must `import app.main` first (mapper configuration).
- Strands Agents: `Agent(...)(prompt, structured_output_model=Model)`; streaming with `stream_async(...)` yields
  `data`, `current_tool_use`, `message` and `result` events; usage in `agent.event_loop_metrics.accumulated_usage`.
- `Tracer.add(phase, tool, **data)`: `name` is a field of `data` (resource name), never positional.
- Inventory filters accept a single value or a list (`routers/inventory._values`); so does `JobFilter`.
- SQLite returns naive datetimes: compare with `_aware()` (see `copilot_plans.py`).
- Any new path that makes a resource compliant or deletes it must call `regression_lifecycle.close()`; any new path
  that changes `deleted_at`, `waived` or `compliant` outside a scan must create a stamped event
  (`resource_state.stamp`), otherwise the Compare waterfall shows a residual.
- Never write DDL by hand: use an Alembic migration (`python -m app.migrate revision -m "…"`).
- SQLite → PostgreSQL copy: `python -m app.db_copy --source sqlite:////app/data/tagrail.db [--check] [--replace]`,
  with the backend stopped.

**Frontend**
- ESLint (React Compiler): no synchronous `setState` in a `useEffect`, no ref read during render; `useCallback` is
  sometimes refused ("preserve-manual-memoization") → define the function inside the effect.
- `react-refresh/only-export-components`: shared constants go in a `.ts` file (e.g. `roomMeta.ts`, `traceMeta.ts`).
- `element.scrollIntoView()` in an effect: use a block body `{ ... }`.
- TanStack Query: never pass an API function that takes parameters directly as `queryFn`
  (`queryFn: api.x.facets` receives the query context) → `queryFn: () => api.x.facets()`.
- `useUrlFilters`: the filter spec must be a module-level constant (stable reference).
