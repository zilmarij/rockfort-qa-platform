import uuid

from sqlalchemy import Boolean, CheckConstraint, Enum, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.permissions import Role
from app.db.base import Base, IdMixin, TimestampMixin
from app.models.organization import Organization


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        # Super admins are platform-level (no org); everyone else must belong to exactly one org.
        CheckConstraint(
            "(role = 'super_admin' AND org_id IS NULL) OR (role <> 'super_admin' AND org_id IS NOT NULL)",
            name="ck_users_org_matches_role",
        ),
    )

    # Not TenantMixin: org_id is nullable for super admins.
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True, nullable=True
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(
        Enum(Role, native_enum=False, length=32, values_callable=lambda e: [r.value for r in e])
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    organization: Mapped[Organization | None] = relationship()
