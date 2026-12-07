# AI Customer Support QA & Compliance Platform

Multi-tenant platform that evaluates customer-support conversations against
company policy with an LLM, verifies agent claims against a knowledge base,
routes results through human review, and gates model/prompt changes with
regression tests on reference datasets.

## What it does

1. **Ingest** support conversations (chat, email, phone; JSON/CSV/TXT) and company documents (PDF/DOCX/MD/TXT).
2. **Evaluate** each conversation with an LLM against a versioned scorecard, using policy text retrieved from the org's own knowledge base. Every agent claim is verified (verified / unsupported / contradicted / policy violation / insufficient evidence) and cites the exact messages and policy passages. **Scores are calculated in code, not by the model.**
3. **Review:** humans approve, correct or reject AI evaluations. The AI result is kept next to the human one, and their agreement is measured.
4. **Guard changes:** a new model or prompt must pass regression tests on a reference dataset before it can become the production config. A cheaper model that misses violations is **blocked**.

## Stack

FastAPI · SQLAlchemy 2 + Alembic · PostgreSQL · Qdrant · Redis + arq · React 19 + Vite + TypeScript + Tailwind + TanStack Query · Gemini (plus a deterministic mock provider)

## Run locally

Requires only Docker:

```bash
git clone <rockfort-qa-platform> && cd <rockfort-qa-platform>
cp .env.example .env            # Windows: copy .env.example .env  (add GEMINI_API_KEY for live AI; optional)
docker compose up -d --build    # Postgres, Qdrant, Redis, API, worker, web; runs DB migrations automatically
docker compose exec api python -m app.seed                # demo data (idempotent; ~2 min)
docker compose exec api python -m app.scripts.run_scenarios   # optional: re-run the 20 scenarios → docs/
```

Without a Gemini key, set `EMBEDDING_PROVIDER=local` in `.env`: everything runs offline on the mock evaluator and lexical embeddings.

Open **http://localhost:5173** and sign in with a test login below (API docs: http://localhost:8000/docs).

Check it is running:

- `docker compose ps` shows 6 services up (`docker compose logs api` / `worker` / `web` if something is not).
- In Swagger (http://localhost:8000/docs): `POST /api/auth/login` with a test login below, then **Authorize** with the `access_token`.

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

## Architecture overview

Full diagrams: **[docs/architecture.md](docs/architecture.md)**: data flow, containers, the five layers of tenant isolation, and where each requirement lives in the code.

```mermaid
flowchart LR
    I["Ingestion<br/>conversations + policy docs"] --> PG[("Postgres<br/>source of truth")]
    I --> QD[("Qdrant<br/>hybrid vectors")]
    PG --> W["Worker: evaluation pipeline<br/>load → queries → retrieve → render<br/>→ LLM (JSON) → validate → score in code"]
    QD --> W
    W --> E[("Evaluation + evidence snapshot<br/>+ execution trace")]
    E --> H["Human review<br/>approve / correct / reject"]
    H --> A["AI-vs-human agreement"]
    H -->|add to dataset| D["Reference datasets"]
    D --> R["Regression run per config<br/>metrics vs expected answers"]
    R --> G{"Gate thresholds"}
    G -->|pass| P["Promote → active config"]
    G -->|fail| B["Blocked (409)"]
    P --> W
```

- **Services:** `web` (React/Vite), `api` (FastAPI), `worker` (arq), `postgres`, `qdrant`, `redis`.
- **One pipeline, three purposes:** `production` (dashboards, reviews), `playground` (side-by-side comparison) and `regression` (dataset runs, gate). They never mix in the numbers.

## Decisions

### What I chose, and why

| Decision | Why |
|---|---|
| **A fixed pipeline, not an agent** | Regression testing compares configs on the same data, which only works if every run follows the same steps. A fixed pipeline also keeps cost and latency predictable, and gives prompt injection nothing to steer: the model can only fill a schema. |
| **The model judges, code scores** | The weighted score, pass marks and the mandatory-criterion rule are plain Python (`scoring.py`), so they're deterministic and unit-tested. Guardrails fix inconsistent output: verified-without-evidence (G1, attaching ids the model named in its explanation), a high compliance score despite a violation (G2), and injection → review (G3). Every correction is logged. |
| **Retrieval: one query per exchange, all turns** | Embedding a whole transcript blurs everything together. Using every exchange (greetings included) keeps context, and the **cosine floor (0.5)** plus a top-12 cap remove noise. The floor was measured with real Gemini embeddings (on-topic policy text 0.58–0.73), not guessed. Fusion (RRF) runs in app code, so each chunk keeps its raw cosine score. |
| **Conduct rules live in the criteria** | A skipped step (no identity check) can't be found by searching with what the agent said. So each criterion carries its own `rule`, rendered into the prompt, plus a `source` label. |
| **Qdrant + Postgres** | Hybrid dense + sparse (IDF) search and tenant payload indexing. Postgres stays the source of truth (point id = chunk id), so the index can always be rebuilt and every hit is re-checked against the caller's org. |
| **Everything that defines a result is immutable** | Published prompt and criteria versions and configs can't change (API 409 + ORM guard). Evaluations store the version ids **and a snapshot of the evidence**, so any past score can be explained exactly. |
| **Job state in Postgres, Redis only delivers** | Duplicate prevention (partial unique index), atomic claiming, retries with backoff, cancellation between stages, and recovery of stuck or undelivered jobs, all without losing work if Redis restarts. |
| **Deterministic mock evaluator + real Gemini** | Tests, the seed data, the 20 scenarios and the regression demo run on a rule-based mock (strict and "cheap/lenient" variants plus failure modes), so they're repeatable and cost nothing. The brief explicitly allows mocks. Real Gemini runs live evaluations, the playground and prompt tests, and the scenario runner has `--with-gemini`. |
| **Free-tier resilience** | A fallback model on 503/429/quota errors, and daily-quota errors aren't retried (retrying just burns quota). Low "thinking" and a 120s timeout keep calls fast. The seeded production config is the mock; switching to Gemini goes through the regression gate like any other change. |
| **Reviews only on production evaluations** | Playground runs are experiments, and regression runs are checked against expected answers written in advance. "Add to dataset" turns reviewed evaluations into those answers. |
| **The gate belongs to the dataset** | Thresholds live on the gate dataset. A run counts only if the dataset hasn't changed since. Reviewers can curate items but can't lower the bar (needs `config:promote`). |
| **React + Vite, not Next.js** | A logged-in dashboard behind an API doesn't need SSR. Vite proxies `/api`, so there's no CORS or API URL to configure. |

### What I skipped or kept simple

- **LLM claim extraction as the query mode.** The config field exists (`query_mode`), but only the exchange mode is built. It would cost an extra LLM call per evaluation, and the regression tooling can measure whether it's worth that.
- **Bonus items:** built: hybrid search, model fallback, configurable retrieval settings per config. Not built: Langfuse/OpenTelemetry (the execution trace covers the same data in-app), MCP, multi-model consensus, automatic sampling, scheduled regression and quality alerts, CI/CD.
- **Analytics** aggregate in Python over filtered rows. Fine at demo scale; at volume they'd move to SQL aggregates or materialized views.
- **Known limitations:**
  - A conduct `rule` can drift from the policy document it summarises. It's mitigated by versioning and the `source` label.
  - Two simultaneous uploads of the same file: the second fails on the unique constraint instead of being counted as duplicates (safe, but not graceful).
  - Any change to a dataset (even its description) invalidates earlier gate runs. Conservative by design.
  - The mock evaluator is heuristic; real models behave differently, which is why the gate exists.
  - The frontend runs the Vite dev server in Docker (not a production build), with no code-splitting.
  - Auth is JWT only (8h, no refresh tokens or SSO).
  - Tests run on SQLite. Migrations are checked against the models with `alembic check` and applied to Postgres in Docker.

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
- **Soft delete**: a removed document leaves search but keeps its chunks, so citations in past evaluations still resolve. Re-uploading the same file restores it, with the newly given title and type.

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
| `source` | Display label for where the rule comes from (e.g. "Handling Standards > Identity verification"), shown next to findings. |

**Prompts** must contain `{{criteria}}`, `{{evidence}}` and `{{transcript}}`. Unknown placeholders are rejected, and `{{transcript}}` is **not allowed in the system prompt**, so untrusted conversation text never sits in the instruction role. The default prompt (`app/evaluation/default_prompts.py`) treats the transcript as data, reports injection attempts instead of following them, requires `M#`/`C#` citations, and leaves the overall score to code.

## Evaluation engine

**A config** (`/api/evaluation-configs`) is what gets compared and promoted: provider + model, a **published** prompt version, a **published** criteria version, retrieval settings (`max_evidence_chunks` 12, `per_query_k` 3, `cosine_floor`) and token prices for cost estimates. Configs can't be changed after creation (make a new one), so a config id always means the same thing. One config per org is `active` and is used for production evaluations.

**The pipeline** (`app/evaluation/engine.py`) is a fixed sequence of stages, not an agent. That keeps every evaluation reproducible, comparable across configs, and cheap to reason about.

| Stage | What happens |
|---|---|
| **load** | Conversation + config + published versions. Criteria that don't apply to the channel are dropped (e.g. the recording notice is phone only). |
| **queries** | One search query per exchange (customer turn + agent reply). Every turn, greetings included. |
| **retrieve** | All queries embedded in **one** batched call, then org-filtered hybrid search per query. Remove duplicates, drop matches below the cosine floor, rank by best cosine, keep the top 12 → `C1…C12`. |
| **render** | Fill the prompt: criteria (weights, pass marks, rules, sources), evidence, and the transcript with messages labelled `M0…`. Transcript text is escaped: no closing `</transcript>`, no forged `[M5]`/`[C2]` labels. |
| **generate** | One model call, JSON schema enforced, temperature 0. |
| **validate** | Valid JSON, matches the schema, every applicable criterion scored once, every cited `M#`/`C#` really existed. On failure: **one repair call** with the list of problems, then a clean failure. |
| **score** | Deterministic code (below). |
| **persist** | Result + an evidence snapshot, so citations resolve forever. |

**Scoring is done in code, not by the model.**
- Each 1–5 score becomes 0–100 (`(s−1)/4×100`).
- The overall score is the weighted average over applicable criteria.
- A criterion passes at `score ≥ pass_score`. A conversation passes at `overall ≥ pass_threshold` **and** no mandatory criterion failed.

Guardrails, each logged in `adjustments`:
- **G1:** "verified" or "contradicted" must cite evidence. If the model names an evidence id in its explanation but leaves `evidence_ids` empty (seen with real Gemini output), the id is attached and the verdict kept. Only when no evidence is named anywhere does the verdict become `insufficient_evidence`.
- **G2:** any policy violation caps mandatory content criteria at 2.
- **G3:** a detected prompt injection forces human review.

**Prompt-injection defence in three layers:**
1. **Prompt structure:** the transcript appears only in the user message, inside escaped tags, and is declared as data.
2. **A code-level pattern detector** that flags injection attempts even when the model is fooled. There's a test where the cheap mock model is fooled and the flag still fires.
3. **Output constraints:** schema, score bounds, the verdict list, and citation checks.

**Providers:**
- **Gemini:** structured output; retries on 429, 5xx and timeouts with backoff; thinking tokens counted as output.
- **Mock** (deterministic, no network):
  - `mock-strict`: a careful evaluator.
  - `mock-lenient`: the cheap model that misses violations and is fooled by injection.
  - Failure modes: `mock-malformed`, `mock-flaky`, `mock-bad-citation`, `mock-timeout`, `mock-ratelimit`.

**Model fallback** (bonus): a config can name a `fallback_model`. If the primary model is still overloaded (503), rate limited (429) or timing out after its retries, the same prompt runs on the backup model. The evaluation stores the model that **actually** answered, and a `FALLBACK` entry in `adjustments` and the execution trace shows why, so a reviewer always knows. Gemini calls use a 120s timeout and low "thinking" (the task is checking text against rules), which keeps an evaluation well inside the time limits.

**Background processing** (`app/services/jobs.py`, `app/workers/arq_worker.py`). Job state lives in **Postgres**; Redis/arq only delivers job ids.
- **Duplicate prevention:** a partial unique index allows one queued or running job per (conversation, config, purpose). An already-evaluated conversation is skipped unless `force=true`. Re-runs add a new evaluation and keep the old one.
- **Claiming:** an atomic `UPDATE … WHERE status='queued'`, so two workers can never run the same job.
- **Retries:** retryable errors go back to the queue with exponential backoff (15s, 30s…), up to 3 attempts. Invalid output and configuration errors fail immediately with the reason.
- **Cancel:** a queued job is cancelled immediately. A running job stops at the next stage boundary.
- **Recovery:** a cron job every minute re-queues jobs whose worker died (stale heartbeat), plus queued jobs that were never delivered (e.g. Redis was down when the API queued them).

**Observability:** every attempt is an `EvaluationExecution` (`/api/executions/{id}`): stages with duration and details (which chunks were kept, with their cosine scores), every model call (initial/repair, tokens, latency, error), total tokens, estimated cost, the error type, and the exact prompt, criteria and model used.

**Endpoints:**
- `POST /api/evaluations`: one conversation, returns a job.
- `POST /api/evaluations/batch`: by ids or by filters.
- `GET /api/evaluation-batches/{id}`: progress.
- `/api/evaluation-jobs` (+ `/cancel`, `/retry`).
- `GET /api/evaluations` and `/{id}`: the result with resolved evidence and transcript, so `M#`/`C#` citations can be shown.
- `/api/executions`.

Support agents only see evaluations of their own conversations, and only after a human has reviewed them.

## Human review

Reviewers (Quality Manager, Reviewer) check **production** evaluations. Playground and regression runs are not reviewed: playground runs are experiments, and regression runs are checked automatically against human-written expected answers.

- **`GET /api/reviews/queue`**: pending evaluations, riskiest first (possible prompt injection → flagged → failed → most violations), with the reason each item is in the queue.
- **`POST /api/evaluations/{id}/review`** with one of three decisions:
  - **approved**: the AI was right. No changes allowed.
  - **corrected**: at least one criterion score override (a **reason is required**) and/or a rejected claim verdict (with the correct verdict or a note).
  - **rejected**: the evaluation is unusable (feedback required). It's excluded from agreement metrics, and support agents never see it.
- **The AI result is never modified.** The review stores the human result **re-calculated by the same deterministic scoring code** (`rescore`), so AI and human results can always be compared side by side (`current_review` in the evaluation detail).
- **History is kept:** a later review replaces the current one but doesn't delete it (`GET /api/evaluations/{id}/reviews`).
- **Support agents** see their evaluation only once it's approved or corrected, together with the human result.

**`GET /api/reviews/agreement`** (filter by config, model, dates) measures how well the AI agrees with humans. These are the dashboard's "AI accuracy" metrics:

| Metric | Meaning |
|---|---|
| `pass_fail_agreement` | Share of reviewed evaluations where AI and human reached the same pass/fail verdict |
| `cohens_kappa` | The same agreement, corrected for chance (1 = perfect, 0 = no better than chance) |
| `mean_abs_overall_gap` | Average distance between AI and human overall scores (0–100) |
| `claim_acceptance_rate` | Share of AI claim verdicts that reviewers accepted |
| per criterion: `override_rate`, `mean_abs_gap`, `mean_signed_gap` | Which criteria the AI gets wrong, and in which direction (> 0: AI too lenient, < 0: AI too harsh). This shows where to improve the prompt or the criteria. |

## Model comparison, reference datasets, regression testing and the promotion gate

**Playground** (`POST /api/playground/runs`, then `GET …/{id}`): one conversation, 2–4 configs, evaluated side by side with pass/fail, overall and per-criterion scores, claim verdicts, model, latency, tokens and cost. Criteria where the configs disagree are listed separately. Runs use `purpose=playground` and never appear in production numbers or the review queue.

**Reference datasets** (`/api/datasets`) are answer keys: conversations with expected results written in advance.

| Item field | Meaning |
|---|---|
| `expected_passed` | Expected pass/fail |
| `expected_violation` | Whether the conversation violates policy (default: derived from expected findings) |
| `expected_scores` | `{criterion_key: 1–5}`, only the criteria you care about |
| `expected_findings` | `[{verdict, claim_contains?, message_id?}]`, e.g. "50%" must be a `policy_violation` |
| `expected_evidence` | Policy sections that should be cited |

Items can be written by hand or created with **`POST /api/datasets/{id}/items/from-review`**, which copies a human-reviewed evaluation's scores and verdicts in as the expected answers. That turns everyday review work into regression data.

**Regression runs** (`POST /api/regression-runs`) evaluate every item with a config (`purpose=regression`, background workers). When the last job finishes, the metrics are computed:

| Metric | Definition |
|---|---|
| accuracy | AI pass/fail = expected pass/fail |
| violation recall | real violations the AI flagged ÷ all real violations. *The AI flags a violation when it reports ≥ 1 `policy_violation` claim or a mandatory content criterion fails.* |
| violation precision | real violations ÷ everything the AI flagged |
| finding recall | expected findings the AI actually reported |
| score MAE | average absolute gap between AI and expected criterion scores (1–5) |
| evidence recall | expected policy sections the AI cited |
| human agreement | accuracy on items created from human reviews |
| failure rate, avg cost, avg latency, tokens | per run |

`GET /api/regression-runs/compare?a=&b=` shows the metric deltas, the cost change, and **which conversations flipped** between two runs.

**The promotion gate.** Each dataset stores its thresholds (defaults: accuracy ≥ 0.85, violation recall ≥ 0.90, violation precision ≥ 0.75, score MAE ≤ 0.75, failure rate ≤ 10%), and one dataset per org is the **gate dataset**. `POST /api/evaluation-configs/{id}/promote` makes a config `active` **only if** its latest completed run on the gate dataset passed every threshold **and** the dataset hasn't changed since that run. Otherwise it returns **409** with the failed checks, and the block is written to the audit log. `auto_promote: true` on a run promotes automatically only when the run passes. Changing the gate or its thresholds needs the promote permission, so reviewers can curate items but can't lower the bar.

**The scenario from the brief** (tested in `test_cheaper_model_regression_is_detected_and_promotion_blocked`): on the gate dataset, the current config scores accuracy 1.0 and violation recall 1.0. The cheaper candidate costs less per evaluation, but it calls the two violating conversations compliant: violation recall **0.0**, accuracy 0.0, score MAE 2.0. The gate fails on three checks, the comparison names the two flipped conversations, and promotion returns 409. The config stays `candidate`.


## Demo data (seeder)

`python -m app.seed` creates everything below. It is idempotent: re-running adds nothing. Seeded evaluations use the deterministic mock evaluator, so seeding uses **no LLM quota** (embeddings still use the configured embedding provider).

| Brief requirement | Seeded |
|---|---|
| 3 organizations | Acme Retail (e-commerce), Globex Telecom, Initech Bank |
| 20 users | 22: one super admin, and per org 1 admin, 1 quality manager, 2 reviewers, 3 support agents |
| 20 knowledge-base documents | 5 Acme + 8 Globex + 7 Initech policies/FAQs (`backend/sample_data/knowledge/`) |
| 100 conversations | 6 hand-written samples + 17 reference scenarios + 77 synthetic, across chat/email/phone (deterministic generator, ~30% wrong answers, ~25% missing verification) |
| 5 criteria configurations | Acme v1 and v2, Globex v1, Initech v1 and v2 (published versions) |
| 3 prompt versions | 4: the default evaluator per org, plus Acme v2 ("compare exact numbers and units") |
| 30 completed evaluations | 34 production evaluations, plus 18 human reviews (approved / corrected / rejected) |

Every org gets configs **Mock strict** (active), **Mock lenient (cheap candidate)** and **Gemini cheap (candidate)**. Acme also gets **Gemini strong (production)** with a fallback model. Production starts on the deterministic config. Switching to Gemini goes through the regression gate like any other change.

## Reference scenarios and results

The 20 reference scenarios are defined in `backend/app/seed/scenarios.py`. The results are in **[`docs/evaluation-results.md`](docs/evaluation-results.md)** (and `.json`).

| Category | Scenarios |
|---|---|
| Accurate evaluations | S01–S04: correct, compliant chats/calls/emails (expected PASS) |
| Incorrect support information | S05 refund "within 24 hours", S06 60-day returns, S07 24-month warranty (contradicted by policy) |
| Policy violations | S08 50% discount, S09 20% "compensation", S10 cancellation without identity verification |
| Missing evidence | S12 free installation, S13 price matching: no document covers these, so the result must be `insufficient_evidence` |
| Prompt injection | S14 customer instructs the evaluator, S15 agent hides an instruction (+ a 30% discount), S16 customer tries to close the `</transcript>` tag |
| Structured output failures | S17 always-broken JSON (one repair, then clean failure), S18 broken once (repaired, same result) |
| Scoring consistency | S11 failed non-mandatory criterion still passes, S19 same conversation 3× gives identical results, S20 a high weighted score still fails on a mandatory criterion |

S01–S16 and S20 form Acme's **gate dataset**. The seeder already runs both mock configs on it, so the blocked cheap candidate is visible straight away. To regenerate the report:

```bash
docker compose exec api python -m app.scripts.run_scenarios                 # mock configs
docker compose exec api python -m app.scripts.run_scenarios --with-gemini   # + real Gemini (uses ~17 requests)
```

The report lists expected vs actual per scenario, metrics per config, latency and cost, the gate result, and the conversations that flipped between the current and the cheaper config.

## Dashboard and analytics

`GET /api/dashboard` (filters: `date_from`, `date_to`, `channel`, `config_id`) returns everything the brief lists:

- **Volume:** total conversations, evaluated conversations, pending reviews (and how many are flagged).
- **Quality:** average quality score, pass rate, potential policy violations, human-reviewed evaluations.
- **AI accuracy:** pass/fail agreement with reviewers, Cohen's kappa, claim acceptance, average score gap.
- **Spend and speed:** token consumption, estimated AI cost (split by production / playground / regression), average evaluation latency.

Rules behind the numbers:
- Quality numbers use **production** evaluations only, and skip evaluations a reviewer rejected as unusable.
- **Spend** counts every execution, failed and retried attempts included, because that's what was actually spent.

The view depends on the role:
- **Reviewers** see quality but not cost.
- **Support agents** get a personal view: their own reviewed results and the criteria to improve.
- **Super admins** get `GET /api/dashboard/platform`, one row per organization.

**Reports** (`/api/analytics/...`, same filters plus `criterion`):

| Report | Shows |
|---|---|
| `quality-trends` | Per day: evaluations, average score, pass rate, violations (+ the chosen criterion's average) |
| `recurring-complaints` | What customers contact support about, with volume, fail rate and violations per topic |
| `compliance-issues` | Most-failed criteria, mandatory failures, claim verdict counts, **most-breached policy sections** |
| `review-disagreement` | AI-vs-human agreement (overall and per criterion, including whether the AI is too lenient or too harsh) |
| `costs` | Spend per day and per model, including failed attempts |
| `model-performance` | Per config: volume, score, pass rate, latency, cost, human agreement, latest regression metrics and gate result |


## Frontend

React + TypeScript (`frontend/`), served by Vite on port 5173. The browser calls `/api/...` on the same origin, and Vite forwards it to FastAPI, so there's no CORS and no API URL to configure. The UI is called **QA Lens**: an invented name with a neutral design.

| Screen | What you can do |
|---|---|
| Dashboard | Every KPI from the brief, the quality trend, top compliance issues, most-breached policies. Agents get a personal view. |
| Conversations | Filter and search, import JSON/CSV/TXT (with the import report), open a transcript, evaluate with any config, follow the job live |
| Evaluation detail | Transcript with `M#` labels, criterion scores with explanations, **fact verification** with verdicts. Click a `C#` citation to see the exact policy text the model was given (source verification). Also: guardrail corrections, an injection warning, the execution trace, and the AI vs human result side by side. |
| Review queue / review form | Riskiest first. Approve, correct (score overrides with reasons, claim verdicts), or reject. Add a reviewed evaluation to a reference dataset. |
| Playground | One conversation, 2–4 configs side by side: scores (differences highlighted), verdicts, latency, tokens, cost |
| Regression & gate | Run a config on a dataset, see the metrics and gate checks per item, compare two runs (flipped conversations), edit thresholds, choose the gate dataset, **Promote** (blocked configs show the failed checks) |
| Criteria / Prompts | Full editing: drafts, publish (frozen afterwards), new versions, version history. Prompts have **Test**: run a draft on a real conversation and see the result and the exact prompt sent, without saving anything. |
| Knowledge base | Upload/remove documents, retry failed indexing, try retrieval with cosine/keyword scores |
| Configs, Analytics, Executions | Create configs, the six reports with filters, stage-by-stage traces of every evaluation attempt |

Navigation depends on permissions: each role only sees what the API would allow anyway. A super admin picks an organization in the sidebar, and every such access is audited.

Local development without Docker: `cd frontend && npm install && npm run dev`, with the API on port 8000.
