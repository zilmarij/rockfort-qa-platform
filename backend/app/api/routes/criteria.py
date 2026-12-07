import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import RequestContext, org_scope, require
from app.core.permissions import Perm
from app.db.session import get_db
from app.models import CriteriaSet
from app.schemas.versioning import (CriteriaSetCreate, CriteriaSetDetail, CriteriaSetOut, CriteriaVersionOut,
                                    CriteriaVersionUpdate, NewVersionRequest)
from app.services import versioning as vs
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/api/criteria-sets", tags=["evaluation criteria"])
K = vs.CRITERIA


def _content(body) -> dict:
    return {"criteria": [c.model_dump(mode="json") for c in body.criteria], "pass_threshold": body.pass_threshold}


@router.get("", response_model=list[CriteriaSetOut])
def list_sets(ctx: RequestContext = Depends(require(Perm.CRITERIA_READ)), db: Session = Depends(get_db)):
    rows = db.scalars(scoped_select(CriteriaSet, org_scope(ctx)).order_by(CriteriaSet.name)).all()
    return [vs.summary(r, CriteriaSetOut) for r in rows]


@router.post("", response_model=CriteriaSetDetail, status_code=status.HTTP_201_CREATED)
def create_set(body: CriteriaSetCreate, ctx: RequestContext = Depends(require(Perm.CRITERIA_MANAGE)),
               db: Session = Depends(get_db)):
    content = _content(body)
    vs.validate_pins(db, org_scope(ctx), content["criteria"])
    parent = vs.create(db, K, org_id=org_scope(ctx), actor_id=ctx.user.id, name=body.name,
                       description=body.description, content=content, change_note=body.change_note)
    return vs.summary(parent, CriteriaSetDetail)


@router.get("/{set_id}", response_model=CriteriaSetDetail)
def get_set(set_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.CRITERIA_READ)),
            db: Session = Depends(get_db)):
    return vs.summary(vs.get_parent_or_404(db, K, set_id, org_scope(ctx)), CriteriaSetDetail)


@router.post("/{set_id}/versions", response_model=CriteriaVersionOut, status_code=status.HTTP_201_CREATED)
def create_version(set_id: uuid.UUID, body: NewVersionRequest,
                   ctx: RequestContext = Depends(require(Perm.CRITERIA_MANAGE)), db: Session = Depends(get_db)):
    parent = vs.get_parent_or_404(db, K, set_id, org_scope(ctx))
    return vs.new_version(db, K, parent, actor_id=ctx.user.id, from_version_id=body.from_version_id,
                          change_note=body.change_note)


@router.put("/{set_id}/versions/{version_id}", response_model=CriteriaVersionOut)
def update_version(set_id: uuid.UUID, version_id: uuid.UUID, body: CriteriaVersionUpdate,
                   ctx: RequestContext = Depends(require(Perm.CRITERIA_MANAGE)), db: Session = Depends(get_db)):
    version = vs.get_version_or_404(db, K, set_id, version_id, org_scope(ctx))
    content = _content(body)
    vs.validate_pins(db, org_scope(ctx), content["criteria"])
    return vs.update_draft(db, K, version, content=content, change_note=body.change_note)


@router.post("/{set_id}/versions/{version_id}/publish", response_model=CriteriaVersionOut)
def publish_version(set_id: uuid.UUID, version_id: uuid.UUID,
                    ctx: RequestContext = Depends(require(Perm.CRITERIA_MANAGE)), db: Session = Depends(get_db)):
    return vs.publish(db, K, vs.get_version_or_404(db, K, set_id, version_id, org_scope(ctx)), actor_id=ctx.user.id)


@router.delete("/{set_id}/versions/{version_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_version(set_id: uuid.UUID, version_id: uuid.UUID,
                   ctx: RequestContext = Depends(require(Perm.CRITERIA_MANAGE)), db: Session = Depends(get_db)):
    parent = vs.get_parent_or_404(db, K, set_id, org_scope(ctx))
    vs.delete_draft(db, K, parent, vs.get_version_or_404(db, K, set_id, version_id, org_scope(ctx)))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
