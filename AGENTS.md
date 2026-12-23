# AGENTS.md

Canonical repository guidance for AI coding agents and contributors. Read this before changing anything in the repository. Backend-specific agents should also read `backend/AGENTS.md` and `backend/README.md`.

## Repository Map

- **`backend/`** — production multi-tenant Employee Attendance & Leave Management SaaS API built with Python 3.14, FastAPI, SQLAlchemy 2.0 (async), PostgreSQL 16, Alembic, and optional Redis. Runs locally, on Neon Serverless PostgreSQL, and on Render via Docker.
- **`frontend/`** — React 19 + TypeScript + Vite SPA managed with Bun. Uses Redux Toolkit, TanStack Query/Table, React Router, Tailwind CSS, shadcn/ui components, Zod, and Axios.
- **`backend/README.md`** — backend setup, API flows, RLS/Neon details, testing, CI/security checks, and Render deployment.
- **`.github/workflows/`** — `ci.yml` (lint, typecheck, migrations, test pyramid, coverage), `security.yml` (secret/SAST/dependency/IaC scans), `keep-warm.yml` (Render cron).
- **`render.yaml`** — Render blueprint for `backend/` with Alembic pre-deploy and `/health/ready` health checks.

## Engineering Rules

- Follow **Clean Architecture** and **SOLID** with strict inward-only dependencies.
  - `app/domain/` must contain pure Python only (stdlib + `app.domain.*`): no FastAPI, SQLAlchemy, Pydantic, Redis, security libraries, or infrastructure imports.
  - `app/application/` may depend only on stdlib, `app.domain.*`, and `app.application.*`.
  - `app/infrastructure/` implements domain ports; `app/presentation/` handles HTTP transport. Keep orchestration in application services, persistence in repositories/UoW, and delivery details in presentation.
  - AST boundary tests in `tests/unit/domain/` and `tests/unit/architecture/` enforce these rules.
- Handle errors deliberately and gracefully:
  - Raise the appropriate `DomainError` subclass in domain/application code.
  - Presentation maps them to RFC 7807 `application/problem+json` responses with stable `code`, `request_id`, and details. Do not leak stack traces, SQL, or secrets in HTTP responses.
  - Add tests for failure and edge-case paths, not just happy paths.
- Keep changes focused and behavior-preserving unless the task asks otherwise. Preserve unrelated user edits and avoid broad drive-by refactors.
- Do not merge pull requests, push to `main`, or deploy to production unless the user explicitly asks. Default workflow is a `feat/*` branch, green checks, and a PR left for user review.
- Never commit `.env` files, real credentials, private keys, certificates, or tokens. Use `.env.example` for configuration documentation.

## Naming Conventions

- Use capability/domain-oriented names for new modules, test directories, helpers, and fixtures (e.g. `identity`, `organization`, `workforce`, `platform_services`, `database`, `api`, `deployment`).
- Do not introduce `phaseN` naming for new code or tests.
- **Exception — Alembic history is immutable:** never rename existing migration files or change deployed `revision` / `down_revision` IDs, including legacy IDs such as `0002_phase2_auth_passkey_columns`, `0003_phase3_onboarding_org`, and `0004_phase4_workforce_helpers`. Create new migrations for schema changes instead.

## Backend Workflow

Run Python/uv commands from `backend/` unless stated otherwise.

### Setup and Run

```bash
cd backend
cp .env.example .env
uv sync --frozen
docker compose up -d
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- ASGI entry point: `app.main:app`; app factory: `app.presentation.main:create_app`.
- Health: `/health/live`, `/health/ready`; Prometheus metrics: `/metrics`; OpenAPI docs: `/docs`.
- Generate production-grade secrets with `uv run python -c "import secrets; print(secrets.token_urlsafe(48))"`.

### Quality Gates

Run before committing backend changes:

```bash
uv run ruff check app tests alembic
uv run mypy app
uv run pytest --cov=app --cov-fail-under=80 -q
```

- Ruff uses Python 3.14, line length 100, and rules including `E`, `W`, `F`, `I`, `B`, `UP`, `SIM`, `ASYNC`, `RUF`.
- Mypy runs on `app` with typed-definition and strictness options in `backend/pyproject.toml`; keep functions fully annotated.
- Coverage gate is **>= 80%**; the current full suite is expected to stay green.

### Test Pyramid and Layout

- Layers: `tests/unit`, `tests/integration`, `tests/contract`, `tests/e2e`, `tests/failure`, `tests/load`.
- `tests/conftest.py` automatically applies markers based on the `tests/<layer>/` directory, so subdirectories are organized by capability, not marker requirements.
- Existing capability modules:
  - `tests/unit/{domain,architecture,identity,organization,workforce,platform_services,deployment}`
  - `tests/integration/{api,database,identity,organization,workforce,platform_services}`
- Run layers selectively with `uv run pytest -m unit -q`, `-m integration`, `-m contract`, `-m e2e`, `-m failure`, `-m load`.
- Integration, E2E, failure, and load tests require PostgreSQL 16. Shared fixtures in `tests/integration/conftest.py` use `TEST_DATABASE_URL` when set, otherwise start an ephemeral local cluster (`initdb`/`pg_ctl`) or fall back to Testcontainers. Runtime paths run as the least-privilege non-`BYPASSRLS` role `eas_app`.
- Contract tests compare live OpenAPI 3.1 output with `tests/contract/openapi_snapshot.json`. Only update the snapshot for intentional, reviewed API changes.
- Legacy capability helpers live in `tests/unit/identity/fakes.py`, `tests/unit/organization/fakes.py`, `tests/unit/workforce/fakes.py`, and integration conftest helpers; reuse them rather than duplicating test wiring.

## Database, Migrations, and RLS

- PostgreSQL 16; async Alembic migrations live in `backend/alembic/versions/` (`0001`–`0004` currently).
- `DATABASE_MIGRATION_URL` is the direct/unpooled owner URL for migrations; runtime can use the least-privilege `DATABASE_APP_URL` (`eas_app`). `app/infrastructure/config/settings.py` normalizes asyncpg URLs and handles Neon SSL/pooler settings.
- Every tenant-owned table must enforce and force Row-Level Security, with policies scoped to `app.current_tenant_id`. Runtime request transactions bind tenant/user context via `SqlAlchemyUnitOfWork.set_tenant_context(...)`.
- When adding a new tenant-scoped table, add its RLS policy/grants/indexes in the migration and update `TENANT_SCOPED_TABLES` in `app/infrastructure/db/models/__init__.py`. Do not weaken RLS or bypass it in application code.
- Keep migrations reversible (CI runs `alembic downgrade base` then `alembic upgrade head`).
- Never edit deployed migration revision IDs or filenames; add a new revision.

## Input Sanitization and API Conventions

- Central helpers: `app/domain/sanitization.py` (framework-free) and `app/presentation/validation.py` (Pydantic annotations + `StrictSchema`).
- Request schemas must use `StrictSchema` (`extra="forbid"`) or equivalent unknown-field rejection to prevent mass assignment, and should reuse shared validators (`PlainText`, `OptionalPlainText`, `MultilineText`, `HttpUrlText`, `PhoneText`, `TimezoneText`, `TenantSlugText`, etc.).
- Plain text is NFC-normalized, trimmed, length-checked, and rejects control/invisible characters; multiline fields normalize line endings. Structured values (emails, tenant slugs, IANA timezones, optional absolute HTTP(S) URLs without credentials) are validated. Header/audit values are scrubbed, CSV exports neutralize spreadsheet formulas, and PDF titles are escaped.
- API routes live under `/api/v1/` (health routes are unversioned). Keep static subpaths before `/{id}` routes to avoid shadowing (contract-tested).
- Preserve idempotency, rate limiting, request IDs, security headers, and RFC 7807 error contracts. All mutating endpoints should remain tenant-scoped and authorization-checked via `CentralAuthorizationPolicy`.

## Security and Deployment

- Authentication: Argon2id password hashing (with legacy bcrypt rehash), short-lived JWT access tokens, rotating refresh tokens, and WebAuthn/passkey sign-count clone detection. Do not weaken these guarantees.
- Production settings refuse weak/placeholder or duplicate `SECRET_KEY`/`JWT_SECRET_KEY` values. Never add real secrets to tests; deterministic fake JWT secrets must use the `test-` prefix so the Gitleaks allowlist in `.gitleaks.toml` only permits intended fixtures.
- Security CI (`.github/workflows/security.yml`) runs on PRs, `main`, and weekly: Gitleaks, Bandit, Semgrep OSS, CodeQL, pip-audit on locked production deps, and Trivy IaC scans.
- Local security checks:
  - From `backend/`: `uvx --from bandit==1.9.4 bandit -r app -ll -ii -q`
  - From repo root: `gitleaks detect --source . --no-git --config .gitleaks.toml --redact --verbose`
- Render deployment uses `backend/Dockerfile` (multi-stage Python 3.14, uv, non-root) and `render.yaml` (`preDeployCommand` runs migrations). Keep `Dockerfile`, `render.yaml`, and `.github/workflows/*` compatible with deployment config unit tests in `tests/unit/deployment/test_deployment_configs.py`.

## Frontend Workflow

Run frontend commands from `frontend/` using Bun (`bun.lock` is tracked):

```bash
bun install --frozen-lockfile
bun run dev      # Vite dev server on http://localhost:3000
bun run lint
bun run build
bun run preview
```

- `VITE_API_URL` is required at dev/build time and should point at the backend API root (for example `http://localhost:8000/api/v1`). Backend `CORS_ORIGINS` must include the frontend origin.
- TypeScript is strict (`noUnusedLocals`, `noUnusedParameters`, `erasableSyntaxOnly`, etc.); use the `@/` alias for `src/`.
- Structure: API clients in `src/api/`, Redux store/slices in `src/store/`, route guards/pages in `src/pages/`, reusable components in `src/components/` (shadcn primitives in `src/components/ui/`), auth state in `src/context/`.
- The frontend has no test script configured; at minimum run `bun run lint` and `bun run build` after changes.

## CI/CD and PR Expectations

- `.github/workflows/ci.yml` runs independent jobs for Ruff, Mypy, Alembic migration round-trip, unit/contract/integration/E2E/failure/load tests, and the full-suite coverage gate against PostgreSQL 16 + Redis 7.
- `.github/workflows/security.yml` and `ci.yml` must stay green before a PR is ready. Composite actions `.github/actions/setup-backend` and `.github/actions/provision-database` define the canonical CI environment and `eas_app` role provisioning.
- Summarize behavior changes, verification commands/results, migration/API/config impacts, and any follow-up risks in the PR description. Do not merge until the user has reviewed.
