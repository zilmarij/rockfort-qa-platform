"""Acme Retail demo setup: knowledge base, scorecard, default prompt, sample conversations, configs.
Idempotent: anything that already exists is left alone."""
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import get_embedder
from app.core.config import get_settings
from app.core.permissions import Role
from app.evaluation.default_prompts import DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_TEMPLATE
from app.models import (ConfigStatus, CriteriaSet, DocType, EvaluationConfig, KnowledgeDocument, Organization,
                        PromptTemplate, User)
from app.rag.vector_store import get_vector_store
from app.schemas.versioning import CriteriaContent
from app.services import versioning as vs
from app.services.ingestion.importer import import_file
from app.services.knowledge import ingest_document

SAMPLES = Path(__file__).resolve().parents[2] / "sample_data"
KB = [("refund_policy.md", DocType.REFUND_GUIDELINE, "Acme Retail Refund Policy"),
      ("shipping_and_delivery.md", DocType.POLICY, "Shipping and Delivery Policy"),
      ("goodwill_and_discounts.md", DocType.POLICY, "Goodwill Gestures and Discounts"),
      ("warranty_faq.md", DocType.FAQ, "Warranty FAQ"),
      ("handling_standards.md", DocType.POLICY, "Call and Chat Handling Standards")]
# Estimated list prices (USD per 1M tokens) at the time of writing. Edit per config if they change.
PRICES = {"strong": {"input_per_1m": 0.375, "output_per_1m": 1.875},
          "cheap": {"input_per_1m": 0.10, "output_per_1m": 0.40},
          "mock": {"input_per_1m": 0.375, "output_per_1m": 1.875}}


def _published(db: Session, kind, parent):
    v = vs.latest_published(db, kind, parent.id, parent.org_id)
    if v is None:
        v = vs.publish(db, kind, parent.versions[0], actor_id=None)
    return v


def seed_acme(db: Session) -> None:
    org = db.scalar(select(Organization).where(Organization.slug == "acme-retail"))
    admin = db.scalar(select(User).where(User.email == "admin@acme-retail.com"))
    if org is None or admin is None:
        raise RuntimeError("run the user seeder first")
    store, embedder = get_vector_store(), get_embedder()

    # knowledge base
    for filename, doc_type, title in KB:
        if db.scalar(select(KnowledgeDocument.id).where(KnowledgeDocument.org_id == org.id,
                                                        KnowledgeDocument.filename == filename)) is None:
            doc = ingest_document(db, store, embedder, org_id=org.id, uploaded_by=admin.id, filename=filename,
                                  data=(SAMPLES / "knowledge" / "acme-retail" / filename).read_bytes(),
                                  title=title, doc_type=doc_type)
            print(f"  kb: {title} -> {doc.status.value} ({doc.chunk_count} chunks)")

    # scorecard
    spec = json.loads((SAMPLES / "criteria" / "retail_qa.json").read_text())
    cset = db.scalar(select(CriteriaSet).where(CriteriaSet.org_id == org.id, CriteriaSet.name == spec["name"]))
    if cset is None:
        content = CriteriaContent.model_validate(spec)
        cset = vs.create(db, vs.CRITERIA, org_id=org.id, actor_id=admin.id, name=spec["name"],
                         description=spec.get("description"), change_note=spec.get("change_note"),
                         content={"criteria": [c.model_dump(mode="json") for c in content.criteria],
                                  "pass_threshold": content.pass_threshold})
    criteria_v = _published(db, vs.CRITERIA, cset)

    # default prompt
    tmpl = db.scalar(select(PromptTemplate).where(PromptTemplate.org_id == org.id,
                                                  PromptTemplate.name == "Default evaluator"))
    if tmpl is None:
        tmpl = vs.create(db, vs.PROMPTS, org_id=org.id, actor_id=admin.id, name="Default evaluator",
                         description="Seeded default QA evaluation prompt", change_note="Initial version",
                         content={"system_prompt": DEFAULT_SYSTEM_PROMPT, "user_template": DEFAULT_USER_TEMPLATE})
    prompt_v = _published(db, vs.PROMPTS, tmpl)

    # sample conversations
    for name in ("acme_chats.json", "acme_calls.csv", "acme_emails.txt"):
        b = import_file(db, org_id=org.id, uploaded_by=admin.id, filename=name,
                        data=(SAMPLES / "conversations" / name).read_bytes())
        if b.imported:
            print(f"  conversations: {name} -> {b.imported} imported")

    # evaluation configs
    s = get_settings()
    has_key = bool(s.gemini_api_key)
    configs = [
        ("Gemini strong (production)", "gemini", s.eval_model_strong, PRICES["strong"]),
        ("Gemini cheap (candidate)", "gemini", s.eval_model_cheap, PRICES["cheap"]),
        ("Mock strict", "mock", "mock-strict", PRICES["mock"]),
        ("Mock lenient (cheap candidate)", "mock", "mock-lenient", PRICES["cheap"]),
    ]
    for name, provider, model, pricing in configs:
        if db.scalar(select(EvaluationConfig.id).where(EvaluationConfig.org_id == org.id,
                                                       EvaluationConfig.name == name)) is None:
            settings = {"max_evidence_chunks": 12, "per_query_k": 3}
            if name.startswith("Gemini strong"):
                settings["fallback_model"] = s.eval_model_cheap  # bonus: model fallback on 503/429/timeouts
            db.add(EvaluationConfig(org_id=org.id, name=name, provider=provider, model=model,
                                    prompt_version_id=prompt_v.id, criteria_version_id=criteria_v.id,
                                    settings=settings, pricing=pricing, created_by=admin.id))
    db.flush()
    if db.scalar(select(EvaluationConfig.id).where(EvaluationConfig.org_id == org.id,
                                                   EvaluationConfig.status == ConfigStatus.ACTIVE)) is None:
        active_name = "Gemini strong (production)" if has_key else "Mock strict"
        db.scalar(select(EvaluationConfig).where(EvaluationConfig.org_id == org.id,
                                                 EvaluationConfig.name == active_name)).status = ConfigStatus.ACTIVE
        print(f"  active config: {active_name}")
    db.commit()
