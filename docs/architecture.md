# Architecture

## 1. Data flow: ingestion → retrieval → AI evaluation → human review → regression testing

```mermaid
flowchart LR
    subgraph ING["1 · Ingestion"]
        direction TB
        CU["Conversations<br/>JSON · CSV · TXT"] --> CP["Parse → one normalized shape<br/>validate · dedupe by content hash<br/>link agent within same org"]
        DU["Policies & FAQs<br/>PDF · DOCX · MD · TXT"] --> DX["Extract text → heading-aware chunks<br/>(title › section prefix)"]
        DX --> EMB["Embed<br/>gemini-embedding-001 (768d)"]
    end

    PG[("PostgreSQL<br/>source of truth<br/>every row has org_id")]
    QD[("Qdrant<br/>dense + sparse (IDF)<br/>payload org_id · is_tenant")]

    CP --> PG
    DX --> PG
    EMB --> QD

    subgraph EVAL["2 · AI evaluation (background worker)"]
        direction TB
        JOB["Job (Postgres state)<br/>Redis/arq delivers id<br/>dedupe · retry · cancel · recover"] --> L["load<br/>conversation · config · published versions<br/>channel-filtered criteria"]
        L --> QY["queries<br/>one per exchange (customer + agent)"]
        QY --> RT["retrieve<br/>1 batched embed · hybrid search per query<br/>org filter · Postgres re-check<br/>cosine floor · top 12 → C1…C12"]
        RT --> RD["render prompt<br/>criteria + rules · evidence · escaped transcript M0…"]
        RD --> LLM["LLM · JSON schema · temp 0<br/>fallback model on 503/429/quota"]
        LLM --> VA["validate<br/>schema · all criteria · cited M#/C# exist<br/>1 repair, then clean failure"]
        VA --> SC["score IN CODE<br/>weighted 0–100 · mandatory rule<br/>guardrails G1 G2 G3"]
    end

    PG --> JOB
    QD --> RT
    SC --> EV[("Evaluation<br/>+ evidence snapshot<br/>+ execution trace")]

    subgraph HR["3 · Human review"]
        direction TB
        RQ["Review queue<br/>injection & failures first"] --> RV["approve · correct (reasons) · reject"]
        RV --> HS["human result re-scored<br/>with the same code<br/>AI result preserved"]
        HS --> AG["AI-vs-human agreement<br/>kappa · per-criterion bias"]
    end

    EV --> RQ

    subgraph REG["4 · Regression testing & promotion gate"]
        direction TB
        DS["Reference datasets<br/>expected pass/fail · violations<br/>scores · findings · evidence"] --> RR["Run a config on the dataset<br/>(purpose = regression)"]
        RR --> MT["accuracy · violation precision/recall<br/>finding recall · score MAE · cost · latency"]
        MT --> GATE{"gate dataset<br/>thresholds met?"}
        GATE -- "yes" --> ACT["promote → active config"]
        GATE -- "no" --> BLK["409 blocked<br/>+ failed checks · audit log"]
    end

    HS -- "add to dataset" --> DS
    ACT -- "used for production jobs" --> JOB
```

## 2. Runtime: containers

```mermaid
flowchart LR
    B["Browser"] -->|":5173"| WEB["web<br/>React + Vite<br/>proxies /api"]
    WEB -->|"/api"| API["api<br/>FastAPI · migrations on start"]
    API --> PG[("postgres")]
    API --> QD[("qdrant")]
    API -->|"enqueue job id"| RD[("redis")]
    RD --> WK["worker<br/>arq · evaluate_job<br/>cron: recover stuck jobs"]
    WK --> PG
    WK --> QD
    WK -->|"generate / embed"| GEM["Gemini API"]
    API -->|"embed (uploads, search)"| GEM
```

## 3. Tenant isolation: five layers

1. **Every request** resolves an org from the user, never from the request body. A super admin must pick one explicitly (`X-Org-Id`), and every such access is audited.
2. **Every tenant table** has a non-null `org_id`, and every query is built with `scoped_select` / `get_scoped_or_404`. Another org's record returns **404, not 403**.
3. **Vector search** requires `org_id` in the function signature and always filters on it (`is_tenant` payload index).
4. **Every retrieved chunk is re-checked in Postgres** against the caller's org, and only active, ready documents pass. A wrongly labelled Qdrant point can't leak text; there's a test that plants one.
5. **Cross-org references are rejected at write time:** agents are only linked within their org, and configs can only use their own org's versions.

## 4. Where each requirement lives

| Requirement | Code |
|---|---|
| Roles and permissions | `backend/app/core/permissions.py`, `app/api/deps.py` |
| Conversation import | `app/services/ingestion/` |
| Knowledge base and RAG | `app/rag/`, `app/services/knowledge.py` |
| Criteria and prompt versioning | `app/models/versioning.py`, `app/services/versioning.py` |
| Evaluation pipeline | `app/evaluation/engine.py` (+ `retrieval`, `rendering`, `validation`, `scoring`, `injection`, `providers/`) |
| Background processing | `app/services/jobs.py`, `app/workers/` |
| Human review | `app/services/reviews.py` |
| Playground, datasets, regression, gate | `app/services/regression.py`, `app/api/routes/regression.py` |
| Observability | `EvaluationExecution` model, `/api/executions` |
| Dashboard and analytics | `app/services/analytics.py` |
| 20 reference scenarios and report | `app/seed/scenarios.py`, `app/scripts/run_scenarios.py`, `docs/evaluation-results.md` |
