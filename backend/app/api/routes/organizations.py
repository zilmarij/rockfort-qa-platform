import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RequestContext, require
from app.core.permissions import Perm
from app.db.session import get_db
from app.models import AuditLog, Organization
from app.schemas.organization import OrganizationCreate, OrganizationOut, OrganizationUpdate

router = APIRouter(prefix="/api/organizations", tags=["organizations"])


@router.get("", response_model=list[OrganizationOut])
def list_orgs(_: RequestContext = Depends(require(Perm.ORG_MANAGE)), db: Session = Depends(get_db)):
    return db.scalars(select(Organization).order_by(Organization.name)).all()


@router.post("", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
def create_org(body: OrganizationCreate, ctx: RequestContext = Depends(require(Perm.ORG_MANAGE)),
               db: Session = Depends(get_db)):
    if db.scalar(select(Organization.id).where(Organization.slug == body.slug)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Slug already in use")
    org = Organization(name=body.name, slug=body.slug)
    db.add(org)
    db.flush()
    db.add(AuditLog(actor_user_id=ctx.user.id, org_id=org.id, action="org.create"))
    db.commit()
    return org


@router.patch("/{org_id}", response_model=OrganizationOut)
def update_org(org_id: uuid.UUID, body: OrganizationUpdate,
               ctx: RequestContext = Depends(require(Perm.ORG_MANAGE)), db: Session = Depends(get_db)):
    org = db.get(Organization, org_id)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(org, field, value)
    db.add(AuditLog(actor_user_id=ctx.user.id, org_id=org.id, action="org.update",
                    detail=body.model_dump(exclude_unset=True)))
    db.commit()
    return org
