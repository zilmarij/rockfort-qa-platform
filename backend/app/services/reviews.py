"""Human review of production evaluations + AI-vs-human agreement metrics.

The AI evaluation is never modified (only its review_status pointer). A human result is
recalculated with the same deterministic scoring code, using the human's scores.
"""
import uuid
from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.evaluation.scoring import rescore
from app.models import (AuditLog, CriteriaSetVersion, Evaluation, EvaluationReview, Purpose, ReviewStatus)
from app.schemas.review import AgreementReport, CriterionAgreement, ReviewCreate


def submit_review(db: Session, ev: Evaluation, body: ReviewCreate, reviewer_id: uuid.UUID) -> EvaluationReview:
    if ev.purpose != Purpose.PRODUCTION:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "only production evaluations are reviewed (playground and regression runs are not)")
    ai_by_key = {r["key"]: r for r in ev.criterion_results}
    overrides, problems = {}, []
    for o in body.criterion_overrides:
        if o.key not in ai_by_key:
            problems.append(f"criterion '{o.key}' was not part of this evaluation")
        elif o.score == ai_by_key[o.key]["score"]:
            problems.append(f"criterion '{o.key}': human score equals the AI score ({o.score}); remove the override")
        else:
            overrides[o.key] = o.score
    for c in body.claim_decisions:
        if c.index >= len(ev.claims):
            problems.append(f"claim index {c.index} does not exist (evaluation has {len(ev.claims)} claims)")
    if problems:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, problems)

    override_log = [{"key": o.key, "ai_score": ai_by_key[o.key]["score"], "human_score": o.score,
                     "reason": o.reason} for o in body.criterion_overrides]
    decisions = {c.index: c for c in body.claim_decisions}
    claim_log, human_claims = [], []
    for i, claim in enumerate(ev.claims):
        d = decisions.get(i)
        verdict = claim["verdict"]
        if d is not None:
            claim_log.append({"index": i, "decision": d.decision, "ai_verdict": claim["verdict"],
                              "corrected_verdict": d.corrected_verdict, "note": d.note})
            if d.decision == "reject" and d.corrected_verdict:
                verdict = d.corrected_verdict
        human_claims.append({**claim, "verdict": verdict, "ai_verdict": claim["verdict"],
                             "human_decision": d.decision if d else None})

    review = EvaluationReview(org_id=ev.org_id, evaluation_id=ev.id, reviewer_id=reviewer_id,
                              decision=ReviewStatus(body.decision), criterion_overrides=override_log,
                              claim_decisions=claim_log, feedback=body.feedback, ai_model=ev.model,
                              human_claims=human_claims if body.decision != "rejected" else [])
    if body.decision != "rejected":
        threshold = db.get(CriteriaSetVersion, ev.criteria_version_id).pass_threshold
        human = rescore(ev.criterion_results, overrides, threshold)
        review.human_overall_score, review.human_passed = human["overall"], human["passed"]
        review.human_mandatory_failed, review.human_criterion_results = human["mandatory_failed"], \
            human["criterion_results"]

    db.execute(update(EvaluationReview).where(EvaluationReview.evaluation_id == ev.id,
                                              EvaluationReview.is_current.is_(True))
               .values(is_current=False).execution_options(synchronize_session=False))
    db.add(review)
    ev.review_status = ReviewStatus(body.decision)
    db.add(AuditLog(actor_user_id=reviewer_id, org_id=ev.org_id, action="evaluation.review",
                    detail={"evaluation_id": str(ev.id), "decision": body.decision,
                            "overrides": len(override_log), "claims_rejected":
                                sum(1 for c in claim_log if c["decision"] == "reject")}))
    db.commit()
    db.refresh(review)
    return review


def current_review(db: Session, evaluation_id: uuid.UUID) -> EvaluationReview | None:
    return db.scalar(select(EvaluationReview).where(EvaluationReview.evaluation_id == evaluation_id,
                                                    EvaluationReview.is_current.is_(True)))


def _kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    """Cohen's kappa for pass/fail: agreement corrected for chance (1 = perfect, 0 = chance level)."""
    n = len(pairs)
    if n == 0:
        return None
    po = sum(a == h for a, h in pairs) / n
    ai_pass = sum(a for a, _ in pairs) / n
    h_pass = sum(h for _, h in pairs) / n
    pe = ai_pass * h_pass + (1 - ai_pass) * (1 - h_pass)
    return round((po - pe) / (1 - pe), 3) if pe < 1 else (1.0 if po == 1 else None)


def agreement(db: Session, org_id: uuid.UUID, *, config_id: uuid.UUID | None = None, model: str | None = None,
              date_from: datetime | None = None, date_to: datetime | None = None) -> AgreementReport:
    q = (select(EvaluationReview, Evaluation).join(Evaluation, Evaluation.id == EvaluationReview.evaluation_id)
         .where(EvaluationReview.org_id == org_id, Evaluation.org_id == org_id,
                EvaluationReview.is_current.is_(True), Evaluation.purpose == Purpose.PRODUCTION))
    if config_id:
        q = q.where(Evaluation.config_id == config_id)
    if model:
        q = q.where(Evaluation.model == model)
    if date_from:
        q = q.where(EvaluationReview.created_at >= date_from)
    if date_to:
        q = q.where(EvaluationReview.created_at <= date_to)
    rows = db.execute(q).all()

    counts = {s: 0 for s in ("approved", "corrected", "rejected")}
    pairs, gaps, per_crit = [], [], {}
    accepted = decided = 0
    for rev, ev in rows:
        counts[rev.decision.value] += 1
        if rev.decision == ReviewStatus.REJECTED:
            continue
        pairs.append((ev.passed, bool(rev.human_passed)))
        gaps.append(abs(ev.overall_score - rev.human_overall_score))
        overridden = {o["key"]: o for o in rev.criterion_overrides}
        for r in ev.criterion_results:
            c = per_crit.setdefault(r["key"], {"n": 0, "overrides": 0, "abs": 0.0, "signed": 0.0})
            c["n"] += 1
            if r["key"] in overridden:
                diff = overridden[r["key"]]["ai_score"] - overridden[r["key"]]["human_score"]
                c["overrides"] += 1
                c["abs"] += abs(diff)
                c["signed"] += diff
        n_claims = len(ev.claims)
        rejected = sum(1 for d in rev.claim_decisions if d["decision"] == "reject")
        decided += n_claims
        accepted += n_claims - rejected

    def avg(xs):
        return round(sum(xs) / len(xs), 3) if xs else None

    return AgreementReport(
        reviewed=len(rows), **counts,
        pass_fail_agreement=avg([1.0 if a == h else 0.0 for a, h in pairs]),
        cohens_kappa=_kappa(pairs), mean_abs_overall_gap=avg(gaps),
        claim_acceptance_rate=round(accepted / decided, 3) if decided else None, claims_decided=decided,
        criteria=[CriterionAgreement(key=k, reviewed=v["n"], override_rate=round(v["overrides"] / v["n"], 3),
                                     mean_abs_gap=round(v["abs"] / v["n"], 3),
                                     mean_signed_gap=round(v["signed"] / v["n"], 3))
                  for k, v in sorted(per_crit.items())],
    )
