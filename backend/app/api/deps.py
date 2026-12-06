"""Request context: who is calling, which org they act in, what they may do."""
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.permissions import Perm, Role, has_permission
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models import AuditLog, Organization, User

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class RequestContext:
    user: User
    role: Role
    # The org this request acts in. None only for a super admin who did not pick one.
    org_id: uuid.UUID | None

    def can(self, perm: Perm) -> bool:
        return has_permission(self.role, perm)

    @property
    def is_super_admin(self) -> bool:
        return self.role == Role.SUPER_ADMIN


def get_context(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    x_org_id: uuid.UUID | None = Header(default=None),
    db: Session = Depends(get_db),
) -> RequestContext:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated",
                                 headers={"WWW-Authenticate": "Bearer"})
    if creds is None:
        raise unauthorized
    user_id = decode_access_token(creds.credentials)
    if user_id is None:
        raise unauthorized
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise unauthorized

    if user.role == Role.SUPER_ADMIN:
        if x_org_id is None:
            return RequestContext(user=user, role=user.role, org_id=None)
        if db.get(Organization, x_org_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
        db.add(AuditLog(actor_user_id=user.id, org_id=x_org_id, action="super_admin.org_access"))
        db.commit()
        return RequestContext(user=user, role=user.role, org_id=x_org_id)

    # Regular users always act in their own org; X-Org-Id is ignored for them.
    org = user.organization
    if org is None or not org.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Organization is inactive")
    return RequestContext(user=user, role=user.role, org_id=user.org_id)


def require(*perms: Perm) -> Callable[..., RequestContext]:
    """Dependency factory: the caller must hold ALL listed permissions."""

    def checker(ctx: RequestContext = Depends(get_context)) -> RequestContext:
        missing = [p.value for p in perms if not ctx.can(p)]
        if missing:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {', '.join(missing)}")
        return ctx

    return checker


def require_any(*perms: Perm) -> Callable[..., RequestContext]:
    """Dependency factory: the caller must hold AT LEAST ONE listed permission
    (e.g. conversation:view_all OR conversation:view_own)."""

    def checker(ctx: RequestContext = Depends(get_context)) -> RequestContext:
        if not any(ctx.can(p) for p in perms):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission")
        return ctx

    return checker


def org_scope(ctx: RequestContext) -> uuid.UUID:
    """The org id an org-level endpoint must filter by."""
    if ctx.org_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Select an organization with the X-Org-Id header")
    return ctx.org_id
