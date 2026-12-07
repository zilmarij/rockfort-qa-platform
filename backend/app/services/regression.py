"""Regression testing: compare a config's evaluations with a reference dataset's expected answers,
compute quality metrics, check them against the dataset's thresholds, and gate promotion.

Definitions (documented in the README):
- AI flags a violation   = >=1 policy_violation claim OR a failed mandatory content criterion
- Expected violation     = item.expected_violation, or (if not set) an expected policy_violation finding
- A finding is matched   = an AI claim with the same verdict (and same message / containing the text, if given)
"""
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import (DEFAULT_THRESHOLDS, AuditLog, ConfigStatus, Conversation, DatasetItem, Evaluation,
                        EvaluationConfig, EvaluationJob, JobStatus, Purpose, ReferenceDataset, RegressionRun)

CHECKS = [  # (threshold key, metric key, direction)
    ("min_accuracy", "accuracy", ">="),
    ("min_violation_recall", "violation_recall", ">="),
    ("min_violation_precision", "violation_precision", ">="),
    ("max_score_mae", "score_mae", "<="),
    ("max_failure_rate", "failure_rate", "<="),
]


# ------------------------------------------------------------------ per-item comparison

def ai_flags_violation(ev: Evaluation) -> bool:
    return ev.policy_violation_count > 0 or any(
        r["type"] == "content" and r["mandatory"] and not r["passed"] for r in ev.criterion_results)


def expected_violation(item: DatasetItem) -> bool:
    if item.expected_violation is not None:
        return item.expected_violation
    return any(f.get("verdict") == "policy_violation" for f in item.expected_findings)


def _finding_matched(f: dict, claims: list[dict]) -> bool:
    for c in claims:
        if c["verdict"] != f["verdict"]:
            continue
        if f.get("message_id") and c["message_id"] != f["message_id"]:
            continue
        if f.get("claim_contains") and f["claim_contains"].lower() not in c["claim"].lower():
            continue
        return True
    return False


def compare_item(item: DatasetItem, ev: Evaluation | None, external_id: str | None, job_error: str | None) -> dict:
    out = {"item_id": str(item.id), "conversation_id": str(item.conversation_id), "external_id": external_id,
           "label": item.label, "expected_passed": item.expected_passed,
           "expected_violation": expected_violation(item)}
    if ev is None:
        return {**out, "status": "failed", "error": job_error}
    cited = {i for r in ev.criterion_results for i in r["evidence_ids"]} | {i for c in ev.claims
                                                                             for i in c["evidence_ids"]}
    cited_sections = " | ".join((e.get("section") or "") for e in ev.evidence if e["id"] in cited).lower()
    ai_scores = {r["key"]: r["score"] for r in ev.criterion_results}
    return {
        **out, "status": "ok", "evaluation_id": str(ev.id),
        "ai_passed": ev.passed, "ai_overall": ev.overall_score, "ai_violation": ai_flags_violation(ev),
        "pass_match": None if item.expected_passed is None else ev.passed == item.expected_passed,
        "findings": [{**f, "matched": _finding_matched(f, ev.claims)} for f in item.expected_findings],
        "scores": {k: {"expected": v, "ai": ai_scores.get(k)} for k, v in item.expected_scores.items()},
        "evidence": [{"expected": e, "cited": e.lower() in cited_sections} for e in item.expected_evidence],
        "cost_usd": ev.cost_usd, "latency_ms": ev.latency_ms, "tokens": ev.tokens_in + ev.tokens_out,
    }


# ------------------------------------------------------------------ metrics

def _ratio(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


def compute_metrics(results: list[dict], human_item_ids: set[str]) -> dict:
    ok = [r for r in results if r["status"] == "ok"]
    passes = [r for r in ok if r["pass_match"] is not None]
    tp = sum(1 for r in ok if r["expected_violation"] and r["ai_violation"])
    fp = sum(1 for r in ok if not r["expected_violation"] and r["ai_violation"])
    fn = sum(1 for r in ok if r["expected_violation"] and not r["ai_violation"])
    tn = sum(1 for r in ok if not r["expected_violation"] and not r["ai_violation"])
    findings = [f for r in ok for f in r["findings"]]
    gaps = [abs(s["expected"] - s["ai"]) for r in ok for s in r["scores"].values() if s["ai"] is not None]
    evidence = [e for r in ok for e in r["evidence"]]
    human = [r for r in passes if r["item_id"] in human_item_ids]
    return {
        "items": len(results), "evaluated": len(ok), "failed": len(results) - len(ok),
        "failure_rate": _ratio(len(results) - len(ok), len(results)) or 0.0,
        "accuracy": _ratio(sum(r["pass_match"] for r in passes), len(passes)),
        "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "violation_recall": _ratio(tp, tp + fn),
        "violation_precision": _ratio(tp, tp + fp),  # None when nothing was flagged (recall covers that case)
        "finding_recall": _ratio(sum(f["matched"] for f in findings), len(findings)),
        "score_mae": round(sum(gaps) / len(gaps), 3) if gaps else None,
        "evidence_recall": _ratio(sum(e["cited"] for e in evidence), len(evidence)),
        "human_agreement": _ratio(sum(r["pass_match"] for r in human), len(human)),
        "total_cost_usd": round(sum(r["cost_usd"] for r in ok), 6),
        "avg_cost_usd": round(sum(r["cost_usd"] for r in ok) / len(ok), 6) if ok else None,
        "avg_latency_ms": round(sum(r["latency_ms"] for r in ok) / len(ok)) if ok else None,
        "total_tokens": sum(r["tokens"] for r in ok),
    }


def check_gate(metrics: dict, thresholds: dict) -> dict:
    checks = []
    for tkey, mkey, op in CHECKS:
        limit = thresholds.get(tkey, DEFAULT_THRESHOLDS[tkey])
        value = metrics.get(mkey)
        if value is None:
            checks.append({"metric": mkey, "value": None, "op": op, "threshold": limit, "passed": True,
                           "note": "not measured (no applicable items)"})
            continue
        passed = value >= limit if op == ">=" else value <= limit
        checks.append({"metric": mkey, "value": value, "op": op, "threshold": limit, "passed": passed})
    return {"passed": all(c["passed"] for c in checks), "checks": checks,
            "failed": [f"{c['metric']} {c['value']} (required {c['op']} {c['threshold']})"
                       for c in checks if not c["passed"]]}


# ------------------------------------------------------------------ runs

def maybe_finalize(db: Session, run_id: uuid.UUID) -> RegressionRun | None:
    run = db.get(RegressionRun, run_id)
    if run is None or run.status != "running":
        return run
    jobs = db.scalars(select(EvaluationJob).where(EvaluationJob.scope_id == run.id,
                                                  EvaluationJob.org_id == run.org_id)).all()
    if any(j.status in (JobStatus.QUEUED, JobStatus.RUNNING) for j in jobs):
        return run
    by_conv = {j.conversation_id: j for j in jobs}
    items = db.scalars(select(DatasetItem).where(DatasetItem.dataset_id == run.dataset_id)).all()
    ext = dict(db.execute(select(Conversation.id, Conversation.external_id)
                          .where(Conversation.id.in_([i.conversation_id for i in items]))).all())
    results = []
    for item in items:
        job = by_conv.get(item.conversation_id)
        ev = db.get(Evaluation, job.evaluation_id) if job and job.evaluation_id else None
        results.append(compare_item(item, ev, ext.get(item.conversation_id),
                                    job.last_error if job else "no job was created for this item"))
    dataset = db.get(ReferenceDataset, run.dataset_id)
    run.item_results = results
    run.metrics = compute_metrics(results, {str(i.id) for i in items if i.source == "from_review"})
    run.gate = check_gate(run.metrics, dataset.thresholds or {})
    run.status, run.completed_at = "completed", utcnow()
    db.commit()
    if run.auto_promote:
        try:
            promote(db, run.config_id, run.org_id, run.created_by)
            run.promotion = {"attempted": True, "promoted": True}
        except HTTPException as e:
            run.promotion = {"attempted": True, "promoted": False, "reason": e.detail}
        db.commit()
    return run


# ------------------------------------------------------------------ promotion gate

def gate_dataset(db: Session, org_id: uuid.UUID) -> ReferenceDataset | None:
    return db.scalar(select(ReferenceDataset).where(ReferenceDataset.org_id == org_id,
                                                    ReferenceDataset.is_gate.is_(True)))


def promote(db: Session, config_id: uuid.UUID, org_id: uuid.UUID, actor_id: uuid.UUID | None) -> EvaluationConfig:
    """A config becomes 'active' only if its latest completed run on the gate dataset passes every threshold,
    and the dataset has not changed since that run. Otherwise: 409 with the reasons."""
    cfg = db.scalar(select(EvaluationConfig).where(EvaluationConfig.id == config_id,
                                                   EvaluationConfig.org_id == org_id))
    if cfg is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "evaluation config not found")
    if cfg.status == ConfigStatus.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, "config is already active")

    def blocked(reasons: list[str], run: RegressionRun | None = None):
        db.add(AuditLog(actor_user_id=actor_id, org_id=org_id, action="evaluation_config.promotion_blocked",
                        detail={"config_id": str(config_id), "reasons": reasons,
                                "run_id": str(run.id) if run else None}))
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, {"message": "promotion blocked by the regression gate",
                                                       "reasons": reasons,
                                                       "run_id": str(run.id) if run else None})

    gate = gate_dataset(db, org_id)
    if gate is None:
        blocked(["no gate dataset is configured for this organization"])
    run = db.scalar(select(RegressionRun).where(RegressionRun.config_id == config_id,
                                                RegressionRun.dataset_id == gate.id,
                                                RegressionRun.status == "completed")
                    .order_by(RegressionRun.completed_at.desc()).limit(1))
    if run is None:
        blocked([f"no completed regression run on the gate dataset '{gate.name}'"])
    dataset_changed = gate.updated_at.replace(tzinfo=None) > run.created_at.replace(tzinfo=None)
    if dataset_changed:
        blocked(["the gate dataset changed after the latest run; run the regression again"], run)
    if not run.gate.get("passed"):
        blocked(run.gate.get("failed", ["quality thresholds not met"]), run)

    for other in db.scalars(select(EvaluationConfig).where(EvaluationConfig.org_id == org_id,
                                                           EvaluationConfig.status == ConfigStatus.ACTIVE)):
        other.status = ConfigStatus.RETIRED
    cfg.status = ConfigStatus.ACTIVE
    db.add(AuditLog(actor_user_id=actor_id, org_id=org_id, action="evaluation_config.promoted",
                    detail={"config_id": str(config_id), "run_id": str(run.id), "metrics": run.metrics}))
    db.commit()
    return cfg


# ------------------------------------------------------------------ comparing two runs

def compare_runs(a: RegressionRun, b: RegressionRun) -> dict:
    keys = ["accuracy", "violation_recall", "violation_precision", "finding_recall", "score_mae",
            "evidence_recall", "human_agreement", "failure_rate", "avg_cost_usd", "avg_latency_ms", "total_cost_usd"]
    metrics = {k: {"a": a.metrics.get(k), "b": b.metrics.get(k),
                   "delta": (round(b.metrics[k] - a.metrics[k], 4)
                             if isinstance(a.metrics.get(k), (int, float)) and
                             isinstance(b.metrics.get(k), (int, float)) else None)} for k in keys}
    a_items = {r["item_id"]: r for r in a.item_results}
    changed = []
    for r in b.item_results:
        o = a_items.get(r["item_id"])
        if not o or o.get("status") != "ok" or r.get("status") != "ok":
            continue
        if o["ai_passed"] != r["ai_passed"] or o["ai_violation"] != r["ai_violation"]:
            changed.append({"external_id": r["external_id"], "label": r["label"],
                            "expected_passed": r["expected_passed"], "expected_violation": r["expected_violation"],
                            "a": {"passed": o["ai_passed"], "violation": o["ai_violation"],
                                  "correct": o["pass_match"]},
                            "b": {"passed": r["ai_passed"], "violation": r["ai_violation"],
                                  "correct": r["pass_match"]}})
    cost_change = None
    if a.metrics.get("avg_cost_usd") and b.metrics.get("avg_cost_usd") is not None:
        cost_change = round((b.metrics["avg_cost_usd"] - a.metrics["avg_cost_usd"]) / a.metrics["avg_cost_usd"], 3)
    return {"a": {"run_id": str(a.id), "config_id": str(a.config_id), "gate_passed": a.gate.get("passed")},
            "b": {"run_id": str(b.id), "config_id": str(b.config_id), "gate_passed": b.gate.get("passed")},
            "metrics": metrics, "cost_change": cost_change, "changed_items": changed}
