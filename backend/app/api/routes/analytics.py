import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import RequestContext, org_scope, require, require_any
from app.core.permissions import Perm
from app.db.session import get_db
from app.models import Channel
from app.services import analytics as an

router = APIRouter(tags=["dashboard & analytics"])
org_analytics = require(Perm.ANALYTICS_ORG)


def filters(date_from: datetime | None = None, date_to: datetime | None = None, channel: Channel | None = None,
            config_id: uuid.UUID | None = None, criterion: str | None = None) -> an.Filters:
    return an.Filters(date_from, date_to, channel.value if channel else None, config_id, criterion)


@router.get("/api/dashboard")
def dashboard(f: an.Filters = Depends(filters),
              ctx: RequestContext = Depends(require_any(Perm.ANALYTICS_ORG, Perm.ANALYTICS_PERSONAL)),
              db: Session = Depends(get_db)):
    """Org KPIs. Support agents get their personal view; cost figures need cost:read."""
    if not ctx.can(Perm.ANALYTICS_ORG):
        return {"scope": "personal", **an.personal_dashboard(db, org_scope(ctx), ctx.user.id, f)}
    return {"scope": "organization", **an.dashboard(db, org_scope(ctx), f, include_costs=ctx.can(Perm.COST_READ))}


@router.get("/api/dashboard/platform")
def platform(ctx: RequestContext = Depends(require(Perm.ANALYTICS_PLATFORM)), db: Session = Depends(get_db)):
    """Super admin: one row per organization."""
    return an.platform_overview(db)


@router.get("/api/analytics/quality-trends")
def quality_trends(f: an.Filters = Depends(filters), ctx: RequestContext = Depends(org_analytics),
                   db: Session = Depends(get_db)):
    return an.quality_trends(db, org_scope(ctx), f)


@router.get("/api/analytics/recurring-complaints")
def recurring_complaints(f: an.Filters = Depends(filters), ctx: RequestContext = Depends(org_analytics),
                         db: Session = Depends(get_db)):
    return an.recurring_complaints(db, org_scope(ctx), f)


@router.get("/api/analytics/compliance-issues")
def compliance_issues(f: an.Filters = Depends(filters), ctx: RequestContext = Depends(org_analytics),
                      db: Session = Depends(get_db)):
    return an.compliance_issues(db, org_scope(ctx), f)


@router.get("/api/analytics/review-disagreement")
def review_disagreement(f: an.Filters = Depends(filters), ctx: RequestContext = Depends(org_analytics),
                        db: Session = Depends(get_db)):
    return an.review_disagreement(db, org_scope(ctx), f)


@router.get("/api/analytics/costs")
def costs(f: an.Filters = Depends(filters), ctx: RequestContext = Depends(require(Perm.COST_READ)),
          db: Session = Depends(get_db)):
    return an.costs(db, org_scope(ctx), f)


@router.get("/api/analytics/model-performance")
def model_performance(f: an.Filters = Depends(filters), ctx: RequestContext = Depends(org_analytics),
                      db: Session = Depends(get_db)):
    out = an.model_performance(db, org_scope(ctx), f)
    if not ctx.can(Perm.COST_READ):
        for r in out:
            r["avg_cost_usd"] = None
            if r["latest_regression"]:
                r["latest_regression"]["avg_cost_usd"] = None
    return out
