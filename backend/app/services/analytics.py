"""Dashboard KPIs and analytics reports.

Quality numbers use PRODUCTION evaluations only (playground/regression runs never count), and skip
evaluations a human rejected as unusable. Token and cost totals come from executions, so failed and
retried attempts are counted too: that is what was actually spent.

Aggregation runs in Python over the filtered rows: simple, database-agnostic and fast at this scale.
At larger volume these would become SQL aggregates or materialized views.
"""
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (Conversation, Evaluation, EvaluationConfig, EvaluationExecution, EvaluationJob, Organization,
                        Purpose, RegressionRun, ReviewStatus)
from app.services.reviews import agreement


@dataclass
class Filters:
    date_from: datetime | None = None
    date_to: datetime | None = None
    channel: str | None = None
    config_id: uuid.UUID | None = None
    criterion: str | None = None


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 2) if xs else None


def production_rows(db: Session, org_id: uuid.UUID, f: Filters, *, include_rejected: bool = False,
                    agent_id: uuid.UUID | None = None):
    q = (select(Evaluation, Conversation).join(Conversation, Conversation.id == Evaluation.conversation_id)
         .where(Evaluation.org_id == org_id, Conversation.org_id == org_id, Evaluation.purpose == Purpose.PRODUCTION))
    if not include_rejected:
        q = q.where(Evaluation.review_status != ReviewStatus.REJECTED)
    if f.date_from:
        q = q.where(Evaluation.created_at >= f.date_from)
    if f.date_to:
        q = q.where(Evaluation.created_at <= f.date_to)
    if f.channel:
        q = q.where(Conversation.channel == f.channel)
    if f.config_id:
        q = q.where(Evaluation.config_id == f.config_id)
    if agent_id:
        q = q.where(Conversation.agent_id == agent_id)
    return db.execute(q.order_by(Evaluation.created_at)).all()


def _spend(db: Session, org_id: uuid.UUID, f: Filters) -> dict:
    q = (select(EvaluationJob.purpose, func.count(EvaluationExecution.id), func.sum(EvaluationExecution.tokens_in),
                func.sum(EvaluationExecution.tokens_out), func.sum(EvaluationExecution.cost_usd))
         .join(EvaluationJob, EvaluationJob.id == EvaluationExecution.job_id)
         .where(EvaluationExecution.org_id == org_id).group_by(EvaluationJob.purpose))
    if f.date_from:
        q = q.where(EvaluationExecution.started_at >= f.date_from)
    if f.date_to:
        q = q.where(EvaluationExecution.started_at <= f.date_to)
    if f.config_id:
        q = q.where(EvaluationJob.config_id == f.config_id)
    by = {}
    for purpose, n, tin, tout, cost in db.execute(q).all():
        by[purpose.value if hasattr(purpose, "value") else purpose] = {
            "executions": n, "tokens_in": int(tin or 0), "tokens_out": int(tout or 0),
            "cost_usd": round(float(cost or 0), 6)}
    total = {k: sum(v[k] for v in by.values()) for k in ("executions", "tokens_in", "tokens_out")}
    total["cost_usd"] = round(sum(v["cost_usd"] for v in by.values()), 6)
    return {"total": total, "by_purpose": by}


def dashboard(db: Session, org_id: uuid.UUID, f: Filters, *, include_costs: bool) -> dict:
    conv_q = select(func.count(Conversation.id)).where(Conversation.org_id == org_id)
    if f.channel:
        conv_q = conv_q.where(Conversation.channel == f.channel)
    if f.date_from:
        conv_q = conv_q.where(Conversation.started_at >= f.date_from)
    if f.date_to:
        conv_q = conv_q.where(Conversation.started_at <= f.date_to)
    rows = production_rows(db, org_id, f, include_rejected=True)
    usable = [ev for ev, _ in rows if ev.review_status != ReviewStatus.REJECTED]
    agr = agreement(db, org_id, config_id=f.config_id, date_from=f.date_from, date_to=f.date_to)
    spend = _spend(db, org_id, f) if include_costs else None
    return {
        "total_conversations": db.scalar(conv_q) or 0,
        "evaluated_conversations": len({ev.conversation_id for ev, _ in rows}),
        "pending_reviews": sum(1 for ev, _ in rows if ev.review_status == ReviewStatus.PENDING),
        "flagged_for_review": sum(1 for ev, _ in rows if ev.needs_review and ev.review_status == ReviewStatus.PENDING),
        "average_quality_score": _avg([ev.overall_score for ev in usable]),
        "pass_rate": _avg([1.0 if ev.passed else 0.0 for ev in usable]),
        "potential_policy_violations": sum(1 for ev in usable if ev.policy_violation_count > 0),
        "human_reviewed_evaluations": agr.reviewed,
        "ai_accuracy": {"pass_fail_agreement": agr.pass_fail_agreement, "cohens_kappa": agr.cohens_kappa,
                        "claim_acceptance_rate": agr.claim_acceptance_rate,
                        "mean_abs_overall_gap": agr.mean_abs_overall_gap, "reviewed": agr.reviewed},
        "tokens": ({"input": spend["total"]["tokens_in"], "output": spend["total"]["tokens_out"]}
                   if spend else None),
        "estimated_cost_usd": spend["total"]["cost_usd"] if spend else None,
        "cost_by_purpose": spend["by_purpose"] if spend else None,
        "average_evaluation_latency_ms": _avg([ev.latency_ms for ev, _ in rows]),
    }


def personal_dashboard(db: Session, org_id: uuid.UUID, agent_id: uuid.UUID, f: Filters) -> dict:
    """Support agents: own conversations, and only results a human has approved or corrected."""
    from app.services.reviews import current_review
    rows = [(ev, c) for ev, c in production_rows(db, org_id, f, agent_id=agent_id)
            if ev.review_status in (ReviewStatus.APPROVED, ReviewStatus.CORRECTED)]
    reviews = [current_review(db, ev.id) for ev, _ in rows]
    fails = Counter(k for r in reviews if r for k in r.human_mandatory_failed)
    weak = Counter(c["key"] for r in reviews if r for c in r.human_criterion_results if not c["passed"])
    own_q = select(func.count(Conversation.id)).where(Conversation.org_id == org_id, Conversation.agent_id == agent_id)
    return {"my_conversations": db.scalar(own_q) or 0, "reviewed_evaluations": len(rows),
            "average_score": _avg([r.human_overall_score for r in reviews if r]),
            "pass_rate": _avg([1.0 if r.human_passed else 0.0 for r in reviews if r]),
            "mandatory_failures": dict(fails), "criteria_to_improve": weak.most_common(5)}


# ------------------------------------------------------------------ reports

def quality_trends(db, org_id, f: Filters) -> list[dict]:
    days = defaultdict(list)
    for ev, _ in production_rows(db, org_id, f):
        days[ev.created_at.date().isoformat()].append(ev)
    out = []
    for day in sorted(days):
        evs = days[day]
        row = {"date": day, "evaluations": len(evs), "average_score": _avg([e.overall_score for e in evs]),
               "pass_rate": _avg([1.0 if e.passed else 0.0 for e in evs]),
               "violations": sum(1 for e in evs if e.policy_violation_count)}
        if f.criterion:
            row["criterion_average"] = _avg([r["score"] for e in evs for r in e.criterion_results
                                             if r["key"] == f.criterion])
        out.append(row)
    return out


def recurring_complaints(db, org_id, f: Filters) -> list[dict]:
    """What customers contact support about (conversation subject), and how well each topic is handled."""
    topics = defaultdict(list)
    for ev, conv in production_rows(db, org_id, f):
        topics[(conv.subject or "(no subject)").strip()].append(ev)
    rows = [{"topic": t, "conversations": len(evs), "average_score": _avg([e.overall_score for e in evs]),
             "fail_rate": _avg([0.0 if e.passed else 1.0 for e in evs]),
             "violations": sum(1 for e in evs if e.policy_violation_count)} for t, evs in topics.items()]
    return sorted(rows, key=lambda r: (-r["conversations"], -(r["fail_rate"] or 0)))


def compliance_issues(db, org_id, f: Filters) -> dict:
    rows = production_rows(db, org_id, f)
    n = len(rows) or 1
    failed = Counter()
    mandatory = Counter()
    verdicts = Counter()
    violated_policies = Counter()
    for ev, _ in rows:
        for r in ev.criterion_results:
            if f.criterion and r["key"] != f.criterion:
                continue
            if not r["passed"]:
                failed[r["key"]] += 1
                if r["mandatory"]:
                    mandatory[r["key"]] += 1
        sections = {e["id"]: e.get("section") or e.get("title") for e in ev.evidence}
        for c in ev.claims:
            verdicts[c["verdict"]] += 1
            if c["verdict"] in ("policy_violation", "contradicted"):
                for eid in c["evidence_ids"][:1]:   # the main policy the claim conflicts with
                    violated_policies[sections.get(eid, eid)] += 1
    return {
        "evaluations": len(rows),
        "failed_criteria": [{"criterion": k, "count": v, "rate": round(v / n, 3)} for k, v in failed.most_common()],
        "mandatory_failures": [{"criterion": k, "count": v} for k, v in mandatory.most_common()],
        "claim_verdicts": dict(verdicts),
        "most_breached_policies": [{"policy_section": k, "count": v} for k, v in violated_policies.most_common(10)],
    }


def review_disagreement(db, org_id, f: Filters) -> dict:
    return agreement(db, org_id, config_id=f.config_id, date_from=f.date_from, date_to=f.date_to).model_dump()


def costs(db, org_id, f: Filters) -> dict:
    q = (select(EvaluationExecution, EvaluationJob.purpose).join(EvaluationJob,
                                                                 EvaluationJob.id == EvaluationExecution.job_id)
         .where(EvaluationExecution.org_id == org_id))
    if f.date_from:
        q = q.where(EvaluationExecution.started_at >= f.date_from)
    if f.date_to:
        q = q.where(EvaluationExecution.started_at <= f.date_to)
    if f.config_id:
        q = q.where(EvaluationJob.config_id == f.config_id)
    by_day, by_model = defaultdict(lambda: [0, 0, 0.0]), defaultdict(lambda: [0, 0, 0.0, 0])
    for ex, _purpose in db.execute(q).all():
        d = by_day[ex.started_at.date().isoformat()]
        d[0] += ex.tokens_in + ex.tokens_out
        d[1] += 1
        d[2] += ex.cost_usd
        m = by_model[ex.model]
        m[0] += ex.tokens_in + ex.tokens_out
        m[1] += 1
        m[2] += ex.cost_usd
        m[3] += 1 if ex.status == "failed" else 0
    return {"summary": _spend(db, org_id, f),
            "by_day": [{"date": k, "executions": v[1], "tokens": v[0], "cost_usd": round(v[2], 6)}
                       for k, v in sorted(by_day.items())],
            "by_model": [{"model": k, "executions": v[1], "tokens": v[0], "cost_usd": round(v[2], 6),
                          "failed": v[3]} for k, v in sorted(by_model.items(), key=lambda x: -x[1][2])]}


def model_performance(db, org_id, f: Filters) -> list[dict]:
    rows = production_rows(db, org_id, f)
    by_cfg = defaultdict(list)
    for ev, _ in rows:
        by_cfg[ev.config_id].append(ev)
    cfgs = db.scalars(select(EvaluationConfig).where(EvaluationConfig.org_id == org_id)).all()
    out = []
    for cfg in cfgs:
        if f.config_id and cfg.id != f.config_id:
            continue
        evs = by_cfg.get(cfg.id, [])
        agr = agreement(db, org_id, config_id=cfg.id, date_from=f.date_from, date_to=f.date_to)
        run = db.scalar(select(RegressionRun).where(RegressionRun.config_id == cfg.id,
                                                    RegressionRun.status == "completed")
                        .order_by(RegressionRun.completed_at.desc()).limit(1))
        out.append({
            "config_id": str(cfg.id), "config": cfg.name, "model": cfg.model, "status": cfg.status.value,
            "production_evaluations": len(evs), "average_score": _avg([e.overall_score for e in evs]),
            "pass_rate": _avg([1.0 if e.passed else 0.0 for e in evs]),
            "avg_latency_ms": _avg([e.latency_ms for e in evs]), "avg_cost_usd": _avg([e.cost_usd for e in evs]),
            "human_agreement": agr.pass_fail_agreement, "reviewed": agr.reviewed,
            "latest_regression": ({k: run.metrics.get(k) for k in ("accuracy", "violation_recall",
                                                                   "violation_precision", "score_mae",
                                                                   "avg_cost_usd", "avg_latency_ms")}
                                  | {"gate_passed": run.gate.get("passed"), "run_id": str(run.id)}) if run else None,
        })
    return sorted(out, key=lambda r: (r["status"] != "active", -r["production_evaluations"]))


def platform_overview(db: Session) -> list[dict]:
    out = []
    for org in db.scalars(select(Organization).order_by(Organization.name)):
        d = dashboard(db, org.id, Filters(), include_costs=True)
        out.append({"org_id": str(org.id), "organization": org.name, "is_active": org.is_active,
                    **{k: d[k] for k in ("total_conversations", "evaluated_conversations", "pending_reviews",
                                         "average_quality_score", "potential_policy_violations",
                                         "estimated_cost_usd")}})
    return out
