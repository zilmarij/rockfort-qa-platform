"""Seeds every organization with knowledge base, scorecards, prompts, conversations, configs,
production evaluations, human reviews, and (Acme) the 20-scenario gate dataset with regression runs.

Everything is idempotent. Evaluations use the deterministic mock evaluator, so seeding costs
no LLM quota (embeddings still use the configured embedding provider).
"""
import json
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.embeddings import get_embedder
from app.core.config import get_settings
from app.evaluation.default_prompts import DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_TEMPLATE
from app.models import (ConfigStatus, Conversation, CriteriaSet, DatasetItem, Evaluation, EvaluationConfig,
                        EvaluationReview, KnowledgeDocument, Organization, PromptTemplate, Purpose,
                        ReferenceDataset, RegressionRun, User, VersionStatus)
from app.rag.vector_store import get_vector_store
from app.schemas.review import ReviewCreate
from app.schemas.versioning import CriteriaContent
from app.seed.content import KB, SAMPLES, TIMELINE_CHECK, scorecards
from app.seed.generator import generate
from app.seed.scenarios import SCENARIOS
from app.services import versioning as vs
from app.services.ingestion.importer import import_file
from app.services.jobs import create_jobs, run_job
from app.services.knowledge import ingest_document
from app.services.reviews import submit_review

GENERATED = {"acme-retail": 11, "globex-telecom": 33, "initech-bank": 33}  # + 6 samples + 17 scenarios = 100
EVALUATIONS = {"acme-retail": 12, "globex-telecom": 11, "initech-bank": 11}  # 34 production evaluations
PRICES = {"strong": {"input_per_1m": 0.375, "output_per_1m": 1.875},
          "cheap": {"input_per_1m": 0.10, "output_per_1m": 0.40}}


def _user(db, email):
    return db.scalar(select(User).where(User.email == email))


def _kb(db, org, admin):
    store, emb = get_vector_store(), get_embedder()
    for filename, doc_type, title in KB[org.slug]:
        if db.scalar(select(KnowledgeDocument.id).where(KnowledgeDocument.org_id == org.id,
                                                        KnowledgeDocument.filename == filename)):
            continue
        doc = ingest_document(db, store, emb, org_id=org.id, uploaded_by=admin.id, filename=filename,
                              data=(SAMPLES / "knowledge" / org.slug / filename).read_bytes(), title=title,
                              doc_type=doc_type)
        print(f"    kb  {title}: {doc.status.value} ({doc.chunk_count} chunks)")


def _criteria(db, org, admin):
    specs = scorecards()[org.slug]
    name = specs[0]["name"]
    cset = db.scalar(select(CriteriaSet).where(CriteriaSet.org_id == org.id, CriteriaSet.name == name))
    if cset is None:
        c = CriteriaContent.model_validate(specs[0])
        cset = vs.create(db, vs.CRITERIA, org_id=org.id, actor_id=admin.id, name=name,
                         description=specs[0].get("description"), change_note=specs[0].get("change_note"),
                         content={"criteria": [x.model_dump(mode="json") for x in c.criteria],
                                  "pass_threshold": c.pass_threshold})
    if cset.versions[0].status == VersionStatus.DRAFT:
        vs.publish(db, vs.CRITERIA, cset.versions[0], actor_id=admin.id)
    for spec in specs[len(cset.versions):]:
        v = vs.new_version(db, vs.CRITERIA, cset, actor_id=admin.id, from_version_id=None,
                           change_note=spec.get("change_note"))
        c = CriteriaContent.model_validate(spec)
        vs.update_draft(db, vs.CRITERIA, v, content={"criteria": [x.model_dump(mode="json") for x in c.criteria],
                                                     "pass_threshold": c.pass_threshold},
                        change_note=spec.get("change_note"))
        vs.publish(db, vs.CRITERIA, v, actor_id=admin.id)
    return vs.latest_published(db, vs.CRITERIA, cset.id, org.id)


def _prompts(db, org, admin):
    tmpl = db.scalar(select(PromptTemplate).where(PromptTemplate.org_id == org.id,
                                                  PromptTemplate.name == "Default evaluator"))
    if tmpl is None:
        tmpl = vs.create(db, vs.PROMPTS, org_id=org.id, actor_id=admin.id, name="Default evaluator",
                         description="QA evaluation prompt", change_note="Initial version",
                         content={"system_prompt": DEFAULT_SYSTEM_PROMPT, "user_template": DEFAULT_USER_TEMPLATE})
    if tmpl.versions[0].status == VersionStatus.DRAFT:
        vs.publish(db, vs.PROMPTS, tmpl.versions[0], actor_id=admin.id)
    if org.slug == "acme-retail" and len(tmpl.versions) == 1:
        v2 = vs.new_version(db, vs.PROMPTS, tmpl, actor_id=admin.id, from_version_id=None,
                            change_note="Ask for exact number/unit comparison on timelines")
        vs.update_draft(db, vs.PROMPTS, v2, content={"system_prompt": DEFAULT_SYSTEM_PROMPT + TIMELINE_CHECK,
                                                     "user_template": DEFAULT_USER_TEMPLATE}, change_note=None)
        vs.publish(db, vs.PROMPTS, v2, actor_id=admin.id)
    return vs.latest_published(db, vs.PROMPTS, tmpl.id, org.id)


def _conversations(db, org, admin):
    def load(name, data):
        b = import_file(db, org_id=org.id, uploaded_by=admin.id, filename=name, data=data)
        if b.imported:
            print(f"    conversations  {name}: {b.imported} imported")
    if org.slug == "acme-retail":
        for name in ("acme_chats.json", "acme_calls.csv", "acme_emails.txt"):
            load(name, (SAMPLES / "conversations" / name).read_bytes())
        load("reference_scenarios.json", json.dumps([s["conversation"] for s in SCENARIOS]).encode())
    load("synthetic.json", json.dumps(generate(org.slug, GENERATED[org.slug])).encode())


def _configs(db, org, admin, prompt_v, criteria_v):
    s = get_settings()
    wanted = [("Mock strict", "mock", "mock-strict", PRICES["strong"], {}),
              ("Mock lenient (cheap candidate)", "mock", "mock-lenient", PRICES["cheap"], {}),
              ("Gemini cheap (candidate)", "gemini", s.eval_model_cheap, PRICES["cheap"], {})]
    if org.slug == "acme-retail":
        wanted.append(("Gemini strong (production)", "gemini", s.eval_model_strong, PRICES["strong"],
                       {"fallback_model": s.eval_model_cheap}))
    for name, provider, model, pricing, extra in wanted:
        if not db.scalar(select(EvaluationConfig.id).where(EvaluationConfig.org_id == org.id,
                                                           EvaluationConfig.name == name)):
            db.add(EvaluationConfig(org_id=org.id, name=name, provider=provider, model=model,
                                    prompt_version_id=prompt_v.id, criteria_version_id=criteria_v.id,
                                    settings={"max_evidence_chunks": 12, "per_query_k": 3, **extra},
                                    pricing=pricing, created_by=admin.id))
    db.flush()
    # Production runs on the deterministic evaluator; switching to Gemini goes through the regression gate.
    if not db.scalar(select(EvaluationConfig.id).where(EvaluationConfig.org_id == org.id,
                                                       EvaluationConfig.status == ConfigStatus.ACTIVE)):
        db.scalar(select(EvaluationConfig).where(EvaluationConfig.org_id == org.id,
                                                 EvaluationConfig.name == "Mock strict")).status = ConfigStatus.ACTIVE
    db.commit()
    return {c.name: c for c in db.scalars(select(EvaluationConfig).where(EvaluationConfig.org_id == org.id))}


def _evaluate(db, org, admin, config, conversation_ids, purpose=Purpose.PRODUCTION, scope=None):
    res = create_jobs(db, org_id=org.id, config=config, conversation_ids=conversation_ids, purpose=purpose,
                      requested_by=admin.id, force=purpose != Purpose.PRODUCTION, scope=scope)
    for job in res.jobs:
        run_job(db, job.id, store=get_vector_store(), embedder=get_embedder())
    return res


def _production(db, org, admin, active):
    done = db.scalar(select(func.count()).where(Evaluation.org_id == org.id,
                                                Evaluation.purpose == Purpose.PRODUCTION)) or 0
    need = EVALUATIONS[org.slug] - done
    if need <= 0:
        return
    convs = db.scalars(select(Conversation).where(Conversation.org_id == org.id,
                                                  ~Conversation.external_id.like("SCN-%"))
                       .order_by(Conversation.started_at)).all()
    evaluated = set(db.scalars(select(Evaluation.conversation_id).where(Evaluation.org_id == org.id)))
    todo = [c for c in convs if c.id not in evaluated][:need]
    _evaluate(db, org, admin, active, [c.id for c in todo])
    # Back-date so quality trends spread over the period the conversations happened in.
    for c in todo:
        for ev in db.scalars(select(Evaluation).where(Evaluation.conversation_id == c.id)):
            if c.started_at:
                ev.created_at = c.started_at + timedelta(hours=2)
    db.commit()
    print(f"    evaluations  {len(todo)} production evaluations ({active.name})")


def _reviews(db, org):
    reviewer = _user(db, f"reviewer1@{org.slug}.com")
    if db.scalar(select(func.count()).where(EvaluationReview.org_id == org.id)):
        return
    evs = db.scalars(select(Evaluation).where(Evaluation.org_id == org.id, Evaluation.purpose == Purpose.PRODUCTION)
                     .order_by(Evaluation.created_at)).all()
    plan = ["approved", "approved", "approved", "corrected", "rejected", "approved"]
    for ev, decision in zip(evs, plan):
        body = {"decision": decision}
        if decision == "corrected":
            c = next(r for r in ev.criterion_results if r["key"] == "communication_quality")
            body["criterion_overrides"] = [{"key": c["key"], "score": 5 if c["score"] < 5 else 4,
                                            "reason": "Reviewer disagrees on tone: listened to the full exchange."}]
        if decision == "rejected":
            body["feedback"] = "Transcript was incomplete (call dropped); evaluation not usable."
        submit_review(db, ev, ReviewCreate.model_validate(body), reviewer.id)
    print(f"    reviews  {min(len(evs), len(plan))} human reviews")


def _gate(db, org, admin, configs):
    ds = db.scalar(select(ReferenceDataset).where(ReferenceDataset.org_id == org.id,
                                                  ReferenceDataset.name == "Acme gate set (reference scenarios)"))
    if ds is None:
        ds = ReferenceDataset(org_id=org.id, name="Acme gate set (reference scenarios)", is_gate=True,
                              description="17 labelled reference scenarios (S01-S16, S20). Promotion gate.",
                              created_by=admin.id)
        db.add(ds)
        db.flush()
        convs = {c.external_id: c.id for c in db.scalars(select(Conversation).where(
            Conversation.org_id == org.id, Conversation.external_id.like("SCN-%")))}
        for s in SCENARIOS:
            e = s["expected"]
            db.add(DatasetItem(org_id=org.id, dataset_id=ds.id, conversation_id=convs[s["conversation"]["external_id"]],
                               label=f"{s['id']} {s['title']}", expected_passed=e.get("expected_passed"),
                               expected_violation=e.get("expected_violation"),
                               expected_scores=e.get("expected_scores", {}),
                               expected_findings=e.get("expected_findings", []),
                               expected_evidence=e.get("expected_evidence", []), notes=e.get("notes")))
        db.commit()
        print(f"    dataset  gate dataset with {len(SCENARIOS)} reference scenarios")
    if db.scalar(select(func.count()).where(RegressionRun.dataset_id == ds.id)):
        return
    from app.services.regression import maybe_finalize
    conv_ids = list(db.scalars(select(DatasetItem.conversation_id).where(DatasetItem.dataset_id == ds.id)))
    for name in ("Mock strict", "Mock lenient (cheap candidate)"):
        run = RegressionRun(org_id=org.id, dataset_id=ds.id, config_id=configs[name].id, total=len(conv_ids),
                            created_by=admin.id)
        db.add(run)
        db.flush()
        _evaluate(db, org, admin, configs[name], conv_ids, purpose=Purpose.REGRESSION, scope=run.id)
        run = maybe_finalize(db, run.id)
        m = run.metrics
        print(f"    regression  {name}: accuracy={m.get('accuracy')} violation_recall={m.get('violation_recall')} "
              f"gate={'PASS' if run.gate.get('passed') else 'BLOCKED'}")


def seed_org(db: Session, slug: str) -> None:
    org = db.scalar(select(Organization).where(Organization.slug == slug))
    admin = _user(db, f"admin@{slug}.com")
    print(f"  {org.name}")
    _kb(db, org, admin)
    criteria_v = _criteria(db, org, admin)
    prompt_v = _prompts(db, org, admin)
    _conversations(db, org, admin)
    configs = _configs(db, org, admin, prompt_v, criteria_v)
    active = next(c for c in configs.values() if c.status == ConfigStatus.ACTIVE)
    _production(db, org, admin, active)
    _reviews(db, org)
    if slug == "acme-retail":
        _gate(db, org, admin, configs)
