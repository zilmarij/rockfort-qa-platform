from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RequestContext, get_context
from app.core.permissions import ROLE_PERMISSIONS
from app.core.security import create_access_token, verify_password
from app.db.session import get_db
from app.models import User
from app.schemas.auth import LoginRequest, MeResponse, TokenResponse

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    # Same message for unknown email and wrong password: no account enumeration.
    if user is None or not verify_password(body.password, user.password_hash) or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if user.organization is not None and not user.organization.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Organization is inactive")
    return TokenResponse(access_token=create_access_token(user.id))


@router.get("/me", response_model=MeResponse)
def me(ctx: RequestContext = Depends(get_context)) -> MeResponse:
    u = ctx.user
    return MeResponse(
        id=u.id, email=u.email, full_name=u.full_name, role=u.role,
        org_id=u.org_id, org_name=u.organization.name if u.organization else None,
        permissions=sorted(p.value for p in ROLE_PERMISSIONS[u.role]),
    )
