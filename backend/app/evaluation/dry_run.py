"""Prompt testing: run the evaluation pipeline with ANY prompt version (drafts included) on one
conversation, using a config's model and criteria. Nothing is saved as an evaluation, so drafts can
be tried before they are published."""
import time
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.ai.embeddings import Embedder
from app.ai.retry import AIProviderError
from app.evaluation.engine import effective_settings
from app.evaluation.injection import detect_injection
from app.evaluation.output_schema import EvaluationOutput
from app.evaluation.providers import MockContext, get_provider
from app.evaluation.rendering import fill, render_criteria, render_evidence, render_transcript, sanitize
from app.evaluation.retrieval import build_queries, gather_evidence
from app.evaluation.scoring import score
from app.evaluation.validation import repair_instructions, validate_output
from app.models import Conversation, CriteriaSetVersion, EvaluationConfig, Organization, PromptVersion
from app.rag.vector_store import VectorStore


def test_prompt(db: Session, store: VectorStore, embedder: Embedder, *, org_id: uuid.UUID, prompt: PromptVersion,
                conversation_id: uuid.UUID, config: EvaluationConfig) -> dict:
    conv = db.scalar(select(Conversation).where(Conversation.id == conversation_id, Conversation.org_id == org_id)
                     .options(selectinload(Conversation.messages)))
    if conv is None:
        raise ValueError("conversation not found")
    cv = db.get(CriteriaSetVersion, config.criteria_version_id)
    criteria = [c for c in cv.criteria if conv.channel.value in c.get("channels", [])]
    settings = effective_settings(config, embedder)
    msgs = conv.messages
    started = time.perf_counter()
    evidence, _ = gather_evidence(db, store, embedder, org_id=org_id, queries=build_queries(msgs),
                                  per_query_k=settings["per_query_k"], max_chunks=settings["max_evidence_chunks"],
                                  cosine_floor=settings["cosine_floor"])
    evidence = [e.as_dict() for e in evidence]
    org = db.get(Organization, org_id)
    values = {"criteria": render_criteria(criteria, cv.pass_threshold), "evidence": render_evidence(evidence),
              "transcript": render_transcript(msgs), "channel": conv.channel.value, "org_name": org.name,
              "pass_threshold": f"{cv.pass_threshold:g}"}
    system = fill(prompt.system_prompt, {k: v for k, v in values.items() if k != "transcript"})
    user = fill(prompt.user_template, values)
    ctx = MockContext(org_name=org.name, channel=conv.channel.value, evidence=evidence, criteria=criteria,
                      messages=[{"id": f"M{m.seq}", "role": m.speaker_role.value, "text": sanitize(m.text)}
                                for m in msgs])
    out = {"model": config.model, "rendered_system": system, "rendered_user": user, "evidence_count": len(evidence),
           "tokens_in": 0, "tokens_out": 0, "repaired": False}
    try:
        provider = get_provider(config.provider, config.model, settings)
        keys, mids, eids = [c["key"] for c in criteria], {f"M{m.seq}" for m in msgs}, {e["id"] for e in evidence}
        r = provider.generate(system, user, EvaluationOutput, context=ctx)
        out["tokens_in"], out["tokens_out"] = r.tokens_in, r.tokens_out
        result, problems = validate_output(r.text, criterion_keys=keys, message_ids=mids, evidence_ids=eids)
        if result is None:
            ctx.repair, out["repaired"] = True, True
            r = provider.generate(system, user + repair_instructions(problems), EvaluationOutput, context=ctx)
            out["tokens_in"] += r.tokens_in
            out["tokens_out"] += r.tokens_out
            result, problems = validate_output(r.text, criterion_keys=keys, message_ids=mids, evidence_ids=eids)
        if result is None:
            out["error"] = "Output failed validation after one repair: " + " | ".join(problems)
            return out
        flags = [{"message_id": f"M{m.seq}", "matches": h} for m in msgs if (h := detect_injection(m.text))]
        s = score(result, criteria=criteria, pass_threshold=cv.pass_threshold, detector_flags=flags, evidence_ids=eids)
        out.update({"passed": s.passed, "overall_score": s.overall, "criterion_results": s.criterion_results,
                    "claims": s.claims, "adjustments": s.adjustments,
                    "latency_ms": int((time.perf_counter() - started) * 1000) +
                    (r.latency_ms if config.provider == "mock" else 0)})
    except AIProviderError as e:
        out["error"] = str(e)
    return out
