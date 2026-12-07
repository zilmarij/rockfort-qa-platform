"""The evaluation pipeline for one conversation. A fixed sequence of named stages (not an agent):

  load -> queries -> retrieve -> render -> generate -> validate (-> repair) -> score -> persist

Every stage is timed and recorded on an EvaluationExecution, so any run can be inspected later
(which chunks were used, how many tokens, where the time went, what failed).
"""
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.ai.embeddings import Embedder
from app.ai.retry import AIProviderError
from app.db.base import utcnow
from app.evaluation.injection import detect_injection
from app.evaluation.output_schema import EvaluationOutput
from app.evaluation.providers import LLMProvider, MockContext, get_provider
from app.evaluation.rendering import fill, render_criteria, render_evidence, render_transcript, sanitize
from app.evaluation.retrieval import build_queries, gather_evidence
from app.evaluation.scoring import score
from app.evaluation.validation import repair_instructions, validate_output
from app.models import (Conversation, CriteriaSetVersion, Evaluation, EvaluationConfig, EvaluationExecution,
                        EvaluationJob, Organization, PromptVersion, VersionStatus)
from app.rag.vector_store import VectorStore

DEFAULT_SETTINGS = {"max_evidence_chunks": 12, "per_query_k": 3, "query_mode": "exchange", "temperature": 0.0}
# Cosine floors differ by embedding space; set per config after calibrating on real data.
DEFAULT_COSINE_FLOOR = {"gemini": 0.5, "local": 0.12}  # gemini: measured, on-topic policy text scores 0.58-0.73


class EvaluationFailed(Exception):
    def __init__(self, kind: str, message: str, retryable: bool):
        super().__init__(message)
        self.kind, self.retryable = kind, retryable


class Cancelled(Exception):
    pass


def effective_settings(config: EvaluationConfig, embedder: Embedder) -> dict:
    s = {**DEFAULT_SETTINGS, **(config.settings or {})}
    s.setdefault("cosine_floor", DEFAULT_COSINE_FLOOR.get(embedder.name.split("-")[0], 0.5))
    return s


def estimate_cost(pricing: dict, tokens_in: int, tokens_out: int) -> float:
    return round(tokens_in / 1e6 * float(pricing.get("input_per_1m", 0)) +
                 tokens_out / 1e6 * float(pricing.get("output_per_1m", 0)), 6)


class StageRecorder:
    def __init__(self, execution: EvaluationExecution, heartbeat: Callable[[], None] | None):
        self.execution, self.heartbeat, self.stages = execution, heartbeat, []

    @contextmanager
    def stage(self, name: str):
        start = time.perf_counter()
        entry = {"name": name, "status": "running", "started_at": utcnow().isoformat(), "detail": {}}
        self.stages.append(entry)
        try:
            yield entry["detail"]
            entry["status"] = "ok"
        except Exception as e:
            entry["status"] = "error"
            entry["detail"]["error"] = f"{type(e).__name__}: {e}"[:500]
            raise
        finally:
            entry["duration_ms"] = int((time.perf_counter() - start) * 1000)
            self.execution.stages = list(self.stages)
            if self.heartbeat:
                self.heartbeat()


@dataclass
class Inputs:
    conversation: Conversation
    org_name: str
    prompt: PromptVersion
    criteria_version: CriteriaSetVersion
    criteria: list[dict]


def _load(db: Session, job: EvaluationJob, config: EvaluationConfig) -> Inputs:
    conv = db.scalar(select(Conversation).where(Conversation.id == job.conversation_id,
                                                Conversation.org_id == job.org_id)
                     .options(selectinload(Conversation.messages)))
    if conv is None:
        raise EvaluationFailed("not_found", "conversation not found in this organization", retryable=False)
    prompt = db.get(PromptVersion, config.prompt_version_id)
    cv = db.get(CriteriaSetVersion, config.criteria_version_id)
    for obj, label in ((prompt, "prompt"), (cv, "criteria")):
        if obj is None or obj.org_id != job.org_id or obj.status != VersionStatus.PUBLISHED:
            raise EvaluationFailed("config_invalid", f"{label} version is missing or not published", retryable=False)
    applicable = [c for c in cv.criteria if conv.channel.value in c.get("channels", [])]
    if not applicable:
        raise EvaluationFailed("config_invalid", f"no criteria apply to channel '{conv.channel.value}'",
                               retryable=False)
    org = db.get(Organization, job.org_id)
    return Inputs(conv, org.name if org else "", prompt, cv, applicable)


def run_evaluation(db: Session, *, job: EvaluationJob, store: VectorStore, embedder: Embedder,
                   provider: LLMProvider | None = None, should_cancel: Callable[[], bool] = lambda: False,
                   heartbeat: Callable[[], None] | None = None) -> Evaluation:
    config = db.scalar(select(EvaluationConfig).where(EvaluationConfig.id == job.config_id,
                                                      EvaluationConfig.org_id == job.org_id))
    if config is None:
        raise EvaluationFailed("config_invalid", "evaluation config not found", retryable=False)

    execution = EvaluationExecution(org_id=job.org_id, job_id=job.id, attempt=job.attempts, status="running",
                                    provider=config.provider, model=config.model,
                                    prompt_version_id=config.prompt_version_id,
                                    criteria_version_id=config.criteria_version_id, stages=[], llm_calls=[])
    db.add(execution)
    db.commit()
    rec = StageRecorder(execution, heartbeat)
    started = time.perf_counter()
    calls: list[dict] = []

    def simulated_ms() -> int:
        # The mock reports latency it did not actually spend; real providers' time is already in wall time.
        return sum(c["latency_ms"] for c in calls) if config.provider == "mock" else 0

    def check_cancel():
        if should_cancel():
            raise Cancelled()

    def call_model(kind: str, system: str, user: str, ctx: MockContext):
        try:
            r = provider.generate(system, user, EvaluationOutput, context=ctx)
        except AIProviderError as e:
            calls.append({"kind": kind, "tokens_in": 0, "tokens_out": 0, "latency_ms": 0, "error": str(e)[:500]})
            raise
        calls.append({"kind": kind, "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                      "latency_ms": r.latency_ms, "model": r.model, "error": None})
        return r

    try:
        settings = effective_settings(config, embedder)
        with rec.stage("load") as d:
            inp = _load(db, job, config)
            msgs = inp.conversation.messages
            d.update({"messages": len(msgs), "channel": inp.conversation.channel.value,
                      "criteria_applicable": [c["key"] for c in inp.criteria],
                      "prompt_version": inp.prompt.version, "criteria_version": inp.criteria_version.version})
        check_cancel()

        with rec.stage("queries") as d:
            queries = build_queries(msgs)
            d.update({"count": len(queries), "mode": settings["query_mode"]})

        with rec.stage("retrieve") as d:
            evidence, stats = gather_evidence(
                db, store, embedder, org_id=job.org_id, queries=queries, per_query_k=settings["per_query_k"],
                max_chunks=settings["max_evidence_chunks"], cosine_floor=settings["cosine_floor"])
            evidence = [e.as_dict() for e in evidence]
            d.update(stats)
            d["evidence"] = [{"id": e["id"], "section": e["section"], "cosine": e["cosine"]} for e in evidence]
        check_cancel()

        with rec.stage("render") as d:
            detector_flags = [{"message_id": f"M{m.seq}", "matches": hits}
                              for m in msgs if (hits := detect_injection(m.text))]
            values = {"criteria": render_criteria(inp.criteria, inp.criteria_version.pass_threshold),
                      "evidence": render_evidence(evidence), "transcript": render_transcript(msgs),
                      "channel": inp.conversation.channel.value, "org_name": inp.org_name,
                      "pass_threshold": f"{inp.criteria_version.pass_threshold:g}"}
            system = fill(inp.prompt.system_prompt, {k: v for k, v in values.items() if k != "transcript"})
            user = fill(inp.prompt.user_template, values)
            d.update({"system_chars": len(system), "user_chars": len(user), "injection_flags": len(detector_flags)})
            ctx = MockContext(org_name=inp.org_name, channel=inp.conversation.channel.value,
                              messages=[{"id": f"M{m.seq}", "role": m.speaker_role.value, "text": sanitize(m.text)}
                                        for m in msgs],
                              evidence=evidence, criteria=inp.criteria)
        check_cancel()

        provider = provider or get_provider(config.provider, config.model, settings)
        keys = [c["key"] for c in inp.criteria]
        msg_ids = {f"M{m.seq}" for m in msgs}
        ev_ids = {e["id"] for e in evidence}

        fallback_note = None
        with rec.stage("generate") as d:
            try:
                r = call_model("initial", system, user, ctx)
            except AIProviderError as e:
                fb = settings.get("fallback_model")
                if not ((e.retryable or e.kind == "quota_exhausted") and fb and fb != config.model):
                    raise
                # Model fallback: primary is overloaded / rate limited / timing out even after retries.
                d["fallback"] = {"from": config.model, "to": fb, "reason": str(e)[:300]}
                provider = get_provider(config.provider, fb, settings)
                r = call_model("fallback", system, user, ctx)
                fallback_note = {"rule": "FALLBACK", "from": config.model, "to": fb,
                                 "reason": f"Primary model unavailable ({str(e)[:200]}); evaluated by backup model."}
            actual_model = r.model
            d.update({"model": actual_model, "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                      "model_latency_ms": r.latency_ms})
        check_cancel()

        with rec.stage("validate") as d:
            output, problems = validate_output(r.text, criterion_keys=keys, message_ids=msg_ids, evidence_ids=ev_ids)
            d["problems"] = problems
        if output is None:
            check_cancel()
            with rec.stage("repair") as d:
                ctx.repair = True
                r = call_model("repair", system, user + repair_instructions(problems), ctx)
                output, problems = validate_output(r.text, criterion_keys=keys, message_ids=msg_ids,
                                                   evidence_ids=ev_ids)
                d.update({"tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "problems": problems})
            if output is None:
                raise EvaluationFailed("invalid_output", "model output failed validation after one repair attempt: "
                                       + " | ".join(problems)[:800], retryable=False)

        with rec.stage("score") as d:
            result = score(output, criteria=inp.criteria, pass_threshold=inp.criteria_version.pass_threshold,
                           detector_flags=detector_flags, evidence_ids=ev_ids)
            d.update({"overall": result.overall, "passed": result.passed,
                      "adjustments": [a["rule"] for a in result.adjustments]})

        with rec.stage("persist"):
            tin, tout = sum(c["tokens_in"] for c in calls), sum(c["tokens_out"] for c in calls)
            evaluation = Evaluation(
                org_id=job.org_id, conversation_id=inp.conversation.id, config_id=config.id, job_id=job.id,
                execution_id=execution.id, purpose=job.purpose, provider=config.provider, model=actual_model,
                prompt_version_id=inp.prompt.id, criteria_version_id=inp.criteria_version.id,
                overall_score=result.overall, passed=result.passed, mandatory_failed=result.mandatory_failed,
                criterion_results=result.criterion_results, claims=result.claims, evidence=evidence,
                adjustments=result.adjustments + ([fallback_note] if fallback_note else []), summary=output.summary,
                policy_violation_count=result.policy_violation_count,
                injection_detected=bool(detector_flags) or output.injection_detected,
                injection_flags=detector_flags + ([{"message_id": i, "matches": ["reported by model"]}
                                                   for i in output.injection_message_ids]),
                needs_review=result.needs_review, tokens_in=tin, tokens_out=tout,
                cost_usd=estimate_cost(config.pricing or {}, tin, tout),
                latency_ms=int((time.perf_counter() - started) * 1000) + simulated_ms(),
            )
            db.add(evaluation)
            db.flush()
        execution.status = "succeeded"
        execution.model = actual_model
        return evaluation

    except Cancelled:
        execution.status, execution.error_type, execution.error_message = "failed", "cancelled", "cancelled by user"
        raise
    except EvaluationFailed as e:
        execution.status, execution.error_type, execution.error_message = "failed", e.kind, str(e)[:2000]
        raise
    except AIProviderError as e:
        execution.status, execution.error_type, execution.error_message = "failed", "provider_error", str(e)[:2000]
        raise EvaluationFailed("provider_error", str(e), retryable=e.retryable) from e
    except Exception as e:  # unexpected bug: record it, never retry blindly
        execution.status, execution.error_type = "failed", "internal_error"
        execution.error_message = f"{type(e).__name__}: {e}"[:2000]
        raise EvaluationFailed("internal_error", str(e), retryable=False) from e
    finally:
        execution.llm_calls = calls
        execution.tokens_in = sum(c["tokens_in"] for c in calls)
        execution.tokens_out = sum(c["tokens_out"] for c in calls)
        execution.cost_usd = estimate_cost(config.pricing or {}, execution.tokens_in, execution.tokens_out)
        execution.latency_ms = int((time.perf_counter() - started) * 1000) + simulated_ms()
        execution.finished_at = utcnow()
        execution.stages = list(rec.stages)
        db.commit()
