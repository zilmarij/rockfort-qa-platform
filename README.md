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

## Conversation import

`POST /api/conversations/import` (multipart `file`, optional `default_channel`).
Allowed for Org Admin, Quality Manager and Super Admin. Sample files: `backend/sample_data/conversations/`.

All three formats are converted into one internal shape (`app/services/ingestion/normalized.py`),
so validation and behaviour are identical whatever the format:

| Format | Layout |
|---|---|
| **JSON** | One conversation object, a list, or `{"conversations": [...]}`. Each has `channel`, `agent_email`, `messages: [{speaker, name, timestamp, text}]`. Unknown fields are kept in `metadata`. |
| **CSV** | One row per message. Required columns: `conversation_id, speaker, text`. Optional: `channel, agent_email, customer_name, subject, timestamp, speaker_name`. Rows with the same `conversation_id` form one conversation, in file order. |
| **TXT** | Optional headers (`Conversation-ID:`, `Channel:`, `Agent-Email:`, `Customer-Name:`, `Subject:`), then lines like `[2026-11-24 08:30:00] Agent (Neha): text`. Lines that do not start a new message continue the previous one (multi-line emails). Conversations are separated by `---`. |

Behaviour:

- **Speaker aliases**: `agent/rep/support` → agent, `customer/client/caller` → customer, `bot/ivr` → system. Times without a timezone are treated as UTC.
- **Per-item errors**: one invalid conversation is reported on the import batch with its reason. The rest of the file still imports. Whole-file problems (bad JSON, missing CSV columns, wrong encoding, over 5 MB) return 400.
- **Deduplication**: a SHA-256 fingerprint of channel + speakers + timestamps + text. It does not depend on file format, so the same chat uploaded as JSON and then CSV is skipped. A unique constraint on `(org_id, content_hash)` backs it up.
- **Agent linking**: `agent_email` is linked only to a **support agent in the same org**. Anything else stays unassigned, with a warning and the raw value kept in `agent_ref`.
- **Visibility**: Support Agents list and open only conversations assigned to them. Anything else returns 404.

## Knowledge base and retrieval (RAG)

Endpoints under `/api/knowledge`: upload (`.pdf`, `.docx`, `.md`, `.txt`), list, detail with chunks,
soft delete, re-index, and `POST /search`, which uses exactly the same retrieval as the evaluator.
Sample policies: `backend/sample_data/knowledge/acme-retail/`.

```
upload → extract text → heading-aware chunks → embed (Gemini) → Qdrant (dense + sparse, org_id payload)
                              │
                              └→ Postgres: document + chunks (source of truth)

query → dense search ┐
      → keyword search┴→ RRF fusion → re-check every hit in Postgres (same org, active, ready) → results
```

- **Extraction**: PDF (pypdf), DOCX (python-docx; headings become Markdown headings), MD/TXT. Image-only PDFs are rejected with a clear message.
- **Chunking** (`app/rag/chunking.py`): split on headings, then pack paragraphs up to 1,200 chars, with about 150 chars of sentence-aligned overlap. Each chunk keeps its heading path, and is embedded as `"<title> > <section>\n<text>"`, so a chunk saying "within 30 days" still carries what the 30 days apply to.
- **Embeddings**: `gemini-embedding-001` at 768 dimensions, with `RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY` task types. Requests are batched, with retries on 429/5xx/timeouts (exponential backoff + jitter) and none on permanent errors. `EMBEDDING_PROVIDER=local` switches to a deterministic offline embedder, used by the tests.
- **Hybrid search**: dense vectors find meaning ("money back" ≈ "refund"). Sparse keyword vectors, with IDF applied by Qdrant, find exact terms ("30 days", order IDs). The two ranked lists are merged with Reciprocal Rank Fusion **in application code**, so each result keeps its raw cosine score. The evaluator uses that score to judge whether evidence is strong enough.
- **Tenant isolation**: (1) `VectorStore.search_*` requires `org_id` and always filters on it. The payload index uses `is_tenant=True`. (2) Every hit is then re-loaded from Postgres with the caller's `org_id`, so even a wrong payload in Qdrant cannot leak another org's text. There is a test that plants exactly that.
- **Postgres is the source of truth.** The Qdrant point id is the chunk id, so re-indexing is an idempotent upsert, and the vector index can be rebuilt from Postgres at any time. Each embedding model gets its own collection, so vectors from different models are never mixed.
- **Failure handling**: if embedding fails (quota, outage), the document is still saved with `status=failed` and the error, and `POST /documents/{id}/reindex` retries without re-uploading.
- **Soft delete**: a removed document leaves search but keeps its chunks, so citations in past evaluations still resolve. Re-uploading the same file restores it.

## Evaluation criteria and prompt versioning

Endpoints: `/api/criteria-sets` and `/api/prompts`. Same lifecycle for both:

```
create  → v1 (draft) ──edit──▶ publish → v1 (published, frozen)
new version → v2 (draft, copied from v1 or any chosen version) ──edit──▶ publish → v2
```

- **Published versions are immutable.** The API returns 409 on edit or delete. An ORM `before_flush` guard also blocks any other code path (a script, a future endpoint) from changing or deleting a published version. Both are tested.
- **One draft at a time** per criteria set or prompt. A new version always starts as a copy and has a change note, so the history reads as a list of deliberate changes.
- Evaluations (next step) record the exact criteria version id, prompt version id and model id they used, so any historical score can be reproduced and explained.

**A criterion** (`sample_data/criteria/retail_qa.json` is a complete set you can paste into `POST /api/criteria-sets`):

| Field | Purpose |
|---|---|
| `type` | `content`: what the agent *stated* (checked against documents). `conduct`: what the agent *did or skipped* (greeting, verification, closing). |
| `weight`, `pass_score` (1–5), `mandatory` | Used by **deterministic** scoring in code. Failing a mandatory criterion fails the conversation whatever the weighted score. |
| `channels` | Limits a criterion to phone/chat/email (e.g. the recording notice is phone only). |
| `rule` | The concrete requirement, rendered into the prompt. This is how **missing** steps are caught: the model knows what should have happened even if the transcript never mentions it. |
| `anchors` | Evidence that always accompanies the criterion: `pinned_sections` (document + heading path, must belong to the same org) or fixed `search_hints`. A skipped step can't be found by searching with what the agent said, so the criterion brings its own evidence. |

**Prompts** must contain `{{criteria}}`, `{{evidence}}` and `{{transcript}}`. Unknown placeholders are rejected, and `{{transcript}}` is **not allowed in the system prompt**, so untrusted conversation text never sits in the instruction role. The default prompt (`app/evaluation/default_prompts.py`) treats the transcript as data, reports injection attempts instead of following them, requires `M#`/`C#` citations, and leaves the overall score to code.
