# AI Customer Support QA & Compliance Platform

Multi-tenant platform that evaluates customer-support conversations against
company policy with an LLM, verifies agent claims against a knowledge base,
routes results through human review, and gates model/prompt changes with
regression tests on reference datasets.

> Work in progress. This README grows with each step.

## Stack

FastAPI · SQLAlchemy 2 + Alembic · PostgreSQL · Qdrant · Redis · React + Vite + TypeScript · Gemini (plus a deterministic mock provider)

## Run locally

Requires only Docker. From the project root:

```bash
cp .env.example .env            # Windows: copy .env.example .env
docker compose up -d --build    # starts Postgres, Qdrant, Redis, API; runs DB migrations automatically
docker compose exec api python -m app.seed   # demo data (idempotent, safe to re-run)
```

Check it is running:

- `docker compose ps` shows 4 services up (`docker compose logs api` if the API is not).
- Open http://localhost:8000/docs, call `POST /api/auth/login` with a test login below,
  click **Authorize**, paste the `access_token`, then try `GET /api/auth/me`.

Reset all data: `docker compose down -v` (deletes the database volume), then repeat the commands above.

## Run tests

Tests use an in-memory database, so they never touch the seeded data.

Inside the container (no local Python needed):

```bash
docker compose exec api pytest
```

Or locally, in a virtual environment (also gives your editor autocomplete):

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest
```

## Test logins (password for all: `Password123!`)

| Role | Email |
|---|---|
| Super Admin | super@qaplatform.dev |
| Org Admin | admin@acme-retail.com |
| Quality Manager | qm@acme-retail.com |
| Reviewer | reviewer1@acme-retail.com |
| Support Agent | agent1@acme-retail.com |

The same pattern exists for `globex-telecom.com` and `initech-bank.com`.

## Roles and permissions

Defined in one place: `backend/app/core/permissions.py`. Endpoints require a
*permission* (e.g. `review:write`), never a role name.

- **Super Admin**: platform-level, no org. Manages organizations. Acts inside an org only by sending `X-Org-Id`, and every such access is written to `audit_logs`.
- **Org Admin**: users, conversations, knowledge base, criteria, prompts, evaluations, config promotion. Does **not** do human review.
- **Quality Manager**: everything an Org Admin does except user management, plus human review and reference datasets.
- **Reviewer**: views, single evaluations, human review, playground, datasets, regression runs. Cannot promote configs or see costs.
- **Support Agent**: only conversations assigned to them, and only evaluations a human has already reviewed.

## Tenant isolation

- Every tenant-owned table has a non-null, indexed `org_id`.
- Queries go through `app/services/tenancy.py` (`scoped_select`, `get_scoped_or_404`).
- Another org's record returns **404, not 403**, so its existence is never revealed.
- The JWT holds only the user id. Role, org and active status are re-read on every request, so deactivation takes effect immediately.
