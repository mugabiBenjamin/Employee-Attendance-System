# Employee Attendance System

A multi-tenant employee attendance, leave, and workforce-management system.

- **Backend** - FastAPI service (clean architecture: domain / application / infrastructure / presentation), Postgres with row-level security, Redis. See [`backend/README.md`](backend/README.md).
- **Frontend** - Vite + React + Redux admin dashboard. See [`frontend/README.md`](frontend/README.md).
- **Deployment** - [`render.yaml`](render.yaml) defines the Render blueprint for both services.

CI, security scanning (Gitleaks, Bandit, Semgrep, CodeQL, pip-audit, Trivy), and Dependabot configuration live under [`.github/`](.github/).
