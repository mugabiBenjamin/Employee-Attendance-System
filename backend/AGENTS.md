# Backend Agent Instructions

Read the repository-wide [AGENTS.md](../AGENTS.md) first — it is the canonical source for architecture rules, commands, testing conventions, security expectations, and workflow. See [README.md](README.md) for detailed backend setup, API flows, RLS/Neon configuration, and deployment.

Quick reminders for work under `backend/`:

- Run `uv`/Python/Alembic/pytest commands from `backend/`.
- Preserve Clean Architecture boundaries enforced by `tests/unit/domain/` and `tests/unit/architecture/`.
- Use capability-based test directories (e.g. `identity`, `organization`, `workforce`, `platform_services`, `database`, `api`); do not introduce `phaseN` names. Never rename deployed Alembic revision IDs or migration filenames.
- Before committing, run `uv run ruff check app tests alembic`, `uv run mypy app`, and the relevant pytest layers — or the full coverage-gated suite for cross-cutting changes.
