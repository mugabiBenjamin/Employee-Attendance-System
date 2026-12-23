# Employee Attendance & Leave Management System — Backend API

Production-grade, **multi-tenant SaaS REST API** built with **Python 3.14**, **FastAPI**, **SQLAlchemy 2.0 (async)**, and **PostgreSQL 16** following **Clean Architecture** and **SOLID** principles.

Designed for local PostgreSQL in development, **Neon Serverless PostgreSQL** in production, and self-contained Docker hosting on **Render** (no Celery worker or mandatory Redis required).

---

## Architecture Overview

The backend enforces strict inward-only dependencies verified by AST boundary tests (`tests/unit/domain/` & `tests/unit/architecture/`):

```plaintext
backend/
├── app/
│   ├── domain/                  # Pure Python 3.14 — ZERO FastAPI/SQLAlchemy/Pydantic/Redis imports
│   │   ├── entities/            # 24 multi-tenant aggregates (Tenant, User, Attendance, Leave, Shift...)
│   │   ├── value_objects/       # Immutable validated types (TenantId, Email, DateRange, Money, ShiftWindow...)
│   │   ├── enums.py             # StrEnums + hierarchical RBAC PERMISSION_GROUPS
│   │   ├── exceptions.py        # DomainError hierarchy (mapped to RFC 7807 in presentation/)
│   │   ├── policies/            # CentralAuthorizationPolicy (RBAC + ReBAC hierarchy + tenant isolation)
│   │   ├── sanitization.py      # NFC text, URL/email/timezone/slug validation, header/log/CSV scrubbing
│   │   └── ports/               # typing.Protocol contracts (UnitOfWork, repositories, CachePort, MailerPort...)
│   ├── application/             # Use-case orchestration — depends ONLY on domain/ + stdlib
│   │   ├── dto/                 # Strict allow-listed command/response dataclasses (no mass assignment)
│   │   ├── services/            # Auth, Audit, Onboarding, Org, Shift, Holiday, Attendance, Corrections, Overtime, Leave
│   │   └── jobs/                # InProcessJobRunner (bounded concurrency, retries) + CSV/PDF/view-refresh handlers
│   ├── infrastructure/          # Concrete adapters implementing domain/ports/
│   │   ├── config/              # pydantic-settings (local Postgres + Neon SSL/pooler auto-detection)
│   │   ├── db/                  # AsyncEngine, SqlAlchemyUnitOfWork, RLS context, 24 ORM models + repositories
│   │   ├── cache/               # Stampede-proof CacheService (single-flight, XFetch, jitter, negative cache, Bloom, Redis+LRU)
│   │   ├── rate_limit/          # 3-layer Token-Bucket limiter (per-endpoint, per-user, per-tenant; Redis Lua + memory)
│   │   ├── resilience/          # Exponential jittered retry, CircuitBreaker, PostgreSQL Idempotency-Key store
│   │   ├── security/            # Argon2id (+ legacy bcrypt rehash), 15m JWTs, rotating refresh tokens, py_webauthn passkeys
│   │   ├── observability/       # structlog JSON logs, Prometheus RED /metrics, OpenTelemetry tracing
│   │   ├── mail/                # Resilient SMTP adapter (timeout + retry + circuit breaker + LogMailer fallback)
│   │   └── reporting/           # ReportLab PDF table renderer
│   └── presentation/            # FastAPI HTTP delivery layer
│       ├── main.py              # App factory, lifespan (cache + job runner + periodic summary refresh), /metrics
│       ├── middleware/          # RequestId, SecurityHeaders, Observability, RateLimit, Idempotency
│       ├── validation.py        # Shared Pydantic sanitizers + StrictSchema (extra='forbid')
│       ├── errors/              # RFC 7807 Problem Details (application/problem+json) handlers
│       ├── dependencies/        # Bearer JWT -> ActorContext, RLS-scoped UoW, service & policy factories
│       └── api/v1/              # Non-shadowed RESTful routers (85 OpenAPI 3.1 routes)
├── alembic/                     # Async Alembic migrations (ENUMs, composite indexes, materialized view, FORCE RLS)
├── tests/                       # 6-layer pyramid with capability-based unit/ and integration/ modules
├── Dockerfile                   # Multi-stage Python 3.14-slim + uv non-root container
├── docker-compose.yml           # Local PostgreSQL 16 + Redis 7
└── pyproject.toml / uv.lock     # Python >=3.14 dependencies & tool config (ruff, mypy, pytest)
```

---

## Local Development Setup

### Prerequisites

- **Python 3.14+** and **[uv](https://docs.astral.sh/uv/)**
- **Docker** (for local PostgreSQL 16 + optional Redis 7 via `docker compose`)

### 1. Install dependencies & configure environment

```bash
cd backend
cp .env.example .env
uv sync --frozen
```

Generate cryptographically strong secrets for `SECRET_KEY` and `JWT_SECRET_KEY`:

```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### 2. Start PostgreSQL 16 (and optional Redis 7)

```bash
docker compose up -d
```

### 3. Run database migrations & start the API

```bash
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Interactive OpenAPI docs: `http://localhost:8000/docs`  
Health probes: `GET /health/live`, `GET /health/ready`  
Prometheus metrics: `GET /metrics`

---

## Database, Neon Serverless & Row-Level Security (RLS)

### Local PostgreSQL vs. Neon Serverless PostgreSQL

Both environments run identical Alembic migrations. `app/infrastructure/config/settings.py` automatically detects Neon URLs (`*.neon.tech` and `-pooler.` endpoints):

- Normalizes `postgres://` / `postgresql://` schemes to `postgresql+asyncpg://`.
- Enforces SSL (`sslmode=require`) automatically for `neon.tech` hosts.
- Disables asyncpg prepared-statement caches (`statement_cache_size=0`) when connected through PgBouncer or a Neon pooler (`-pooler.` or `DATABASE_USE_POOLER=true`).
- Enables `pool_pre_ping=true` and `pool_recycle=300` to recover cleanly from Neon scale-to-zero.

Recommended Neon environment variables:

- `DATABASE_URL`: Pooled runtime connection string (`-pooler.` endpoint) using a least-privilege role.
- `DATABASE_MIGRATION_URL`: Direct (unpooled) owner connection string used by `alembic upgrade head`.
- `DATABASE_APP_URL` *(optional)*: Overrides `DATABASE_URL` at runtime when separating owner vs. runtime credentials locally.

### Least-Privilege RLS Role (`eas_app`)

All 23 tenant-scoped tables enforce `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` with policies scoped to `current_setting('app.current_tenant_id', true)::uuid`. Because PostgreSQL superusers and `BYPASSRLS` roles bypass RLS policies, production and integration tests run runtime queries as a least-privilege `NOSUPERUSER NOBYPASSRLS` role (`eas_app`):

```sql
CREATE ROLE eas_app LOGIN PASSWORD '<strong-password>' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
```

Migrations (`0001`–`0004`) automatically grant `SELECT/INSERT/UPDATE/DELETE` on tables, `USAGE/SELECT` on sequences, and `EXECUTE` on `SECURITY DEFINER` tenant-lookup/view-refresh helpers whenever `eas_app` exists. Every request transaction binds `SET LOCAL app.current_tenant_id` and `SET LOCAL app.current_user_id` via `SqlAlchemyUnitOfWork.set_tenant_context(...)`.

---

## Core SaaS Flows

### 1. Multi-Tenant Onboarding

1. **Register Tenant** — `POST /api/v1/onboarding/tenants/register`  
   Atomically creates the tenant, seeds 5 default RBAC roles (`employee`, `manager`, `hr`, `admin`, `super_admin`), seeds starter Annual/Sick `leave_policies`, creates the `"General"` department, creates the founding `super_admin` (Argon2id), sets the `HttpOnly` refresh cookie, and returns an access token.
2. **Invite Employee** — `POST /api/v1/onboarding/invitations` *(HR/Admin)*  
   Generates a single-use, 72-hour SHA-256-hashed invite token (`<tenant_uuid>.<secret>`) with pre-assigned role, department, supervisor, employee type, and optional shift pattern. List active invites via `GET /api/v1/onboarding/invitations`.
3. **Accept Invitation** — `POST /api/v1/onboarding/invitations/accept`  
   Validates the invite token, creates the user, assigns role + primary department (synced with `users.department_id`) + reporting hierarchy + initial `leave_balances` + optional `shift_assignment`, and issues a session.
4. **Onboarding Checklist** — `GET /api/v1/onboarding/status`  
   Returns completion flags (`profile_completed`, `has_emergency_contact`, `has_passkey`, `has_primary_department`, `has_active_shift`) and `completion_percentage`.

### 2. Authentication, Passkeys (WebAuthn) & Password Reset

- **Password Login**: `POST /api/v1/auth/login` (Argon2id primary with transparent legacy bcrypt rehash; returns 15m JWT access token + `HttpOnly; SameSite=Lax` refresh cookie).
- **Rotating Refresh Tokens**: `POST /api/v1/auth/refresh` rotates the opaque refresh token; reusing an already-rotated token immediately revokes the entire token family.
- **Logout**: `POST /api/v1/auth/logout` revokes the refresh token in PostgreSQL, clears the cookie, and logs `LOGOUT`.
- **Passkeys / WebAuthn**: `POST /api/v1/auth/passkeys/register/{options,verify}` and `POST /api/v1/auth/passkeys/login/{options,verify}` (enforces monotonic `sign_count` clone detection; single-use challenges are Redis-backed across workers when `REDIS_URL` is set).
- **Password Reset**: `POST /api/v1/auth/password-reset/{request,confirm}` issues single-use hashed tokens and revokes all active refresh sessions on confirmation.

### 3. Safe Retries with `Idempotency-Key`

Mutating `/api/v1/*` endpoints (`POST`, `PUT`, `PATCH`) support an `Idempotency-Key` header (1–128 chars `[A-Za-z0-9_-:.]`):

- Replaying the same key with the same request body returns the stored status/JSON with `X-Idempotency-Replayed: true` without duplicating writes.
- Reusing the same key with a different payload returns `409 Conflict` (`application/problem+json`, `code: "idempotency_conflict"`).
- Invalid or overlong keys return `400 Bad Request` (`code: "invalid_idempotency_key"`).
- Safe response headers (`Location`, `ETag`, `Cache-Control`, `Vary`) are stored and replayed.

---

## Input Sanitization & Error Handling

- **Centralized input hygiene** — `app/domain/sanitization.py` provides framework-free helpers reused by domain entities, application DTOs, and the HTTP boundary.
- **Plain text** — NFC-normalized, trimmed, length-checked, and rejected when empty or containing disallowed control/invisible formatting characters. Multiline fields normalize CRLF/CR to LF and permit only line breaks and tabs.
- **Structured values** — Emails, tenant slugs, IANA timezones, and optional absolute `http`/`https` URLs (no embedded credentials or unsafe schemes such as `javascript:`/`data:`) are validated at the boundary and in domain value objects/DTOs.
- **Strict request schemas** — `app/presentation/validation.py` reuses domain sanitizers through Pydantic `AfterValidator`s; request models inherit `StrictSchema` (`extra="forbid"`) to prevent mass assignment.
- **Safe logs, mail, and exports** — Untrusted header values (e.g. `User-Agent`) and audit payloads are scrubbed, mail headers are validated, CSV cells neutralize spreadsheet formula prefixes, and PDF titles are scrubbed/XML-escaped.
- **Consistent errors** — Domain exceptions map to RFC 7807 `application/problem+json` responses with stable `code`, `request_id`, structured `details`/`errors`, and `WWW-Authenticate`/`Retry-After` headers where applicable. Unexpected failures return a generic problem response without leaking internals.

---

## Testing, Linting & Type Checking

All quality checks run from `backend/`:

```bash
# Lint & static type checking
uv run ruff check app tests alembic
uv run mypy app

# Full 6-layer test pyramid with coverage gate
uv run pytest --cov=app --cov-fail-under=80 -v

# Run individual test pyramid layers
uv run pytest -m unit -v          # Pure domain, policy engine, services, cache/breaker/jobs
uv run pytest -m contract -v      # OpenAPI 3.1 snapshot drift, route shadowing, RFC 7807 schemas
uv run pytest -m integration -v   # Real PostgreSQL (RLS isolation, EXPLAIN indexes, Alembic, API)
uv run pytest -m e2e -v           # Multi-step journeys (onboarding, attendance/leave, security/passkeys)
uv run pytest -m failure -v       # Chaos tests (Redis down, SMTP breaker, lock contention, races)
uv run pytest -m load -v          # Headless Locust smoke test against live Uvicorn + Postgres
```

To run the interactive Locust load profile manually against a running server:

```bash
uv run locust -f tests/load/locustfile.py --host http://localhost:8000
```

### Test layout

Tests are organized by capability rather than implementation history. Layer markers are applied automatically from `tests/<layer>/` paths (see `tests/conftest.py`), with capability subdirectories such as:

- `tests/unit/` — `domain/`, `architecture/`, `identity/`, `organization/`, `workforce/`, `platform_services/`, `deployment/`
- `tests/integration/` — `api/`, `database/`, `identity/`, `organization/`, `workforce/`, `platform_services/`
- `tests/contract/`, `tests/e2e/`, `tests/failure/`, `tests/load/`

Use capability-based names for new tests and helpers. Do not introduce `phaseN` naming; existing `phaseN` strings in deployed Alembic revision IDs and filenames are intentionally preserved.

Integration, E2E, failure, and load tests run against real PostgreSQL 16. Fixtures resolve a database from `TEST_DATABASE_URL` when set, otherwise start an isolated local cluster (`initdb`/`pg_ctl`) or fall back to Testcontainers. Runtime paths are exercised with the least-privilege `eas_app` role.

---

## CI & Security Checks

- **`.github/workflows/ci.yml`** — Runs Ruff, Mypy, Alembic upgrade/downgrade/upgrade round-trip, all six test pyramid layers, and the >=80% coverage gate against PostgreSQL 16 and Redis 7.
- **`.github/workflows/security.yml`** — Runs on pull requests, pushes to `main`, and weekly on Monday 06:00 UTC:
  - **Gitleaks** secret scan (pinned release, checksum-verified, `.gitleaks.toml`; only deterministic `test-*` JWT fixtures are allowlisted)
  - **Bandit** Python SAST (`app` only, pinned version)
  - **Semgrep OSS** Python and OWASP Top Ten rules (ERROR severity gates)
  - **CodeQL** Python security-extended analysis
  - **pip-audit** against the locked production dependency export
  - **Trivy** IaC misconfiguration scan (HIGH/CRITICAL, Dockerfile/deployment config)

Run the local equivalents from the repository root/backend as needed:

```bash
# From backend/
uv run ruff check app tests alembic
uv run mypy app
uvx --from bandit==1.9.4 bandit -r app -ll -ii -q

# From the repository root
gitleaks detect --source . --no-git --config .gitleaks.toml --redact --verbose
```

---

## Repository & Agent Guidance

See [backend/AGENTS.md](AGENTS.md) for the backend-specific pointer and the root [AGENTS.md](../AGENTS.md) for repository-wide architecture rules, commands, testing conventions, and security expectations.

---

## Deploying to Render & Keep-Warm Cron

1. **Blueprint Deploy (`render.yaml`)**:  
   Connect this repository in Render using the root `render.yaml` blueprint. Render builds `backend/Dockerfile` (`rootDir: backend`), runs `preDeployCommand: uv run alembic upgrade head`, and monitors `healthCheckPath: /health/ready`.
2. **Required Render Environment Variables**:
   - `DATABASE_URL` — Neon Serverless PostgreSQL connection string (`sslmode=require`).
   - `DATABASE_MIGRATION_URL` — Direct (unpooled) Neon connection string for Alembic migrations.
   - `WEBAUTHN_RP_ID` & `WEBAUTHN_ORIGIN` — Your production domain and frontend origin.
   - `CORS_ORIGINS` — JSON array of allowed frontend origins.
   - `REDIS_URL` *(optional)* — When set, cache, rate limiting, and WebAuthn challenges are shared across workers; otherwise the built-in in-memory LRU cache, limiter, and challenge store are used automatically.
   - `TRUSTED_PROXY_HOPS` — Number of reverse-proxy hops trusted for `X-Forwarded-For` (set to `1` on Render; `0` ignores the header).
   - `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` *(optional)* — Falls back to structured JSON logging when unset.
   - `SECRET_KEY` and `JWT_SECRET_KEY` are auto-generated by `render.yaml` (`generateValue: true`).
3. **14-Minute Keep-Warm Cron (`.github/workflows/keep-warm.yml`)**:  
   To prevent Render free-tier 15-minute idle spin-downs, set the GitHub Actions repository variable **`RENDER_API_URL`** (e.g., `https://your-service.onrender.com`) under **Settings → Secrets and variables → Actions → Variables**. The scheduled workflow pings `${RENDER_API_URL}/health/ready` every 14 minutes (`*/14 * * * *`).
