import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RequestContext, org_scope, require
from app.core.permissions import Perm, Role
from app.core.security import hash_password
from app.db.session import get_db
from app.models import AuditLog, User
from app.schemas.user import UserCreate, UserOut, UserUpdate
from app.services.tenancy import get_scoped_or_404, scoped_select

router = APIRouter(prefix="/api/users", tags=["users"])


def _reject_super_admin_role(role: Role | None) -> None:
    if role == Role.SUPER_ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Super admins cannot be created or assigned here")


@router.get("", response_model=list[UserOut])
def list_users(ctx: RequestContext = Depends(require(Perm.USER_MANAGE)), db: Session = Depends(get_db)):
    org_id = org_scope(ctx)
    return db.scalars(scoped_select(User, org_id).order_by(User.created_at)).all()


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, ctx: RequestContext = Depends(require(Perm.USER_MANAGE)),
                db: Session = Depends(get_db)):
    org_id = org_scope(ctx)
    _reject_super_admin_role(body.role)
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    user = User(org_id=org_id, email=email, full_name=body.full_name,
                password_hash=hash_password(body.password), role=body.role)
    db.add(user)
    db.flush()
    db.add(AuditLog(actor_user_id=ctx.user.id, org_id=org_id, action="user.create",
                    detail={"user_id": str(user.id), "role": body.role.value}))
    db.commit()
    return user


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.USER_MANAGE)),
             db: Session = Depends(get_db)):
    return get_scoped_or_404(db, User, user_id, org_scope(ctx))


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, body: UserUpdate,
                ctx: RequestContext = Depends(require(Perm.USER_MANAGE)), db: Session = Depends(get_db)):
    org_id = org_scope(ctx)
    user = get_scoped_or_404(db, User, user_id, org_id)
    _reject_super_admin_role(body.role)
    if user.id == ctx.user.id and (body.role is not None or body.is_active is False):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot change your own role or deactivate yourself")

    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(user, field, value)
    db.add(AuditLog(actor_user_id=ctx.user.id, org_id=org_id, action="user.update",
                    detail={"user_id": str(user.id), **{k: str(v) for k, v in changes.items()}}))
    db.commit()
    return user
