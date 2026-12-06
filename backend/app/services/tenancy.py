"""Tenant isolation helpers.

Rule: any query on a tenant-owned table is built from `scoped_select` or
`get_scoped_or_404`. Records belonging to another org are reported as
404 (not 403) so their existence is never revealed.
"""
import uuid
from typing import TypeVar

from fastapi import HTTPException, status
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

T = TypeVar("T")


def scoped_select(model: type[T], org_id: uuid.UUID) -> Select:
    return select(model).where(model.org_id == org_id)  # type: ignore[attr-defined]


def get_scoped_or_404(db: Session, model: type[T], obj_id: uuid.UUID, org_id: uuid.UUID) -> T:
    obj = db.scalar(scoped_select(model, org_id).where(model.id == obj_id))  # type: ignore[attr-defined]
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{model.__name__} not found")
    return obj
