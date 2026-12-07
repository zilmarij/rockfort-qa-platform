"""Draft/publish workflow shared by criteria sets and prompt templates.

Rules:
- A parent has numbered versions 1..n. At most one draft at a time.
- Drafts are editable and deletable. Published versions are frozen (API returns 409; the ORM guard
  in models/versioning.py blocks any other code path).
- A new version always starts as a copy (of the latest version, or a chosen one), so edits are
  incremental and the change note explains what moved.
"""
import uuid
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import (AuditLog, CriteriaSet, CriteriaSetVersion, KnowledgeDocument, PromptTemplate,
                        PromptVersion, VersionStatus)


@dataclass(frozen=True)
class VersionedKind:
    label: str
    parent: type
    version: type
    fk: str
    content_fields: tuple[str, ...]


CRITERIA = VersionedKind("criteria set", CriteriaSet, CriteriaSetVersion, "criteria_set_id",
                         ("criteria", "pass_threshold"))
PROMPTS = VersionedKind("prompt template", PromptTemplate, PromptVersion, "template_id",
                        ("system_prompt", "user_template"))


def get_parent_or_404(db: Session, kind: VersionedKind, parent_id: uuid.UUID, org_id: uuid.UUID):
    obj = db.scalar(select(kind.parent).where(kind.parent.id == parent_id, kind.parent.org_id == org_id))
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{kind.label} not found")
    return obj


def get_version_or_404(db: Session, kind: VersionedKind, parent_id: uuid.UUID, version_id: uuid.UUID,
                       org_id: uuid.UUID):
    v = db.scalar(select(kind.version).where(kind.version.id == version_id, kind.version.org_id == org_id,
                                              getattr(kind.version, kind.fk) == parent_id))
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{kind.label} version not found")
    return v


def summary(parent, cls):
    published = [v.version for v in parent.versions if v.status == VersionStatus.PUBLISHED]
    out = cls.model_validate(parent)
    out.latest_published_version = max(published) if published else None
    out.has_draft = any(v.status == VersionStatus.DRAFT for v in parent.versions)
    return out


def validate_pins(db: Session, org_id: uuid.UUID, criteria: list[dict]) -> None:
    """Pinned evidence must be documents of the SAME org (no cross-tenant pinning)."""
    doc_ids = {uuid.UUID(str(p["document_id"])) for c in criteria for p in c.get("anchors", {}).get("pinned_sections", [])}
    if not doc_ids:
        return
    found = set(db.scalars(select(KnowledgeDocument.id).where(KnowledgeDocument.id.in_(doc_ids),
                                                              KnowledgeDocument.org_id == org_id)))
    missing = doc_ids - found
    if missing:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"pinned document(s) not found in this organization: {', '.join(map(str, missing))}")


def create(db: Session, kind: VersionedKind, *, org_id: uuid.UUID, actor_id: uuid.UUID, name: str,
           description: str | None, content: dict, change_note: str | None):
    if db.scalar(select(kind.parent.id).where(kind.parent.org_id == org_id, kind.parent.name == name)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"a {kind.label} named '{name}' already exists")
    parent = kind.parent(org_id=org_id, name=name, description=description)
    db.add(parent)
    db.flush()
    db.add(kind.version(org_id=org_id, **{kind.fk: parent.id}, version=1, status=VersionStatus.DRAFT,
                        change_note=change_note or "Initial version", created_by=actor_id, **content))
    db.add(AuditLog(actor_user_id=actor_id, org_id=org_id, action=f"{kind.parent.__tablename__}.create",
                    detail={"id": str(parent.id), "name": name}))
    db.commit()
    db.refresh(parent)
    return parent


def update_draft(db: Session, kind: VersionedKind, version, *, content: dict, change_note: str | None):
    if version.status != VersionStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "published versions are immutable; create a new version to make changes")
    for field, value in content.items():
        setattr(version, field, value)
    if change_note is not None:
        version.change_note = change_note
    db.commit()
    return version


def new_version(db: Session, kind: VersionedKind, parent, *, actor_id: uuid.UUID, from_version_id: uuid.UUID | None,
                change_note: str | None):
    draft = db.scalar(select(kind.version).where(getattr(kind.version, kind.fk) == parent.id,
                                                 kind.version.status == VersionStatus.DRAFT))
    if draft is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"version {draft.version} is already a draft; edit or "
                                                      "publish it first")
    source = (get_version_or_404(db, kind, parent.id, from_version_id, parent.org_id) if from_version_id
              else max(parent.versions, key=lambda v: v.version))
    next_no = (db.scalar(select(func.max(kind.version.version))
                         .where(getattr(kind.version, kind.fk) == parent.id)) or 0) + 1
    v = kind.version(org_id=parent.org_id, **{kind.fk: parent.id}, version=next_no, status=VersionStatus.DRAFT,
                     change_note=change_note or f"Copied from v{source.version}", created_by=actor_id,
                     **{f: getattr(source, f) for f in kind.content_fields})
    parent.versions.append(v)  # keeps the in-memory relationship in sync with the database
    db.commit()
    return v


def publish(db: Session, kind: VersionedKind, version, *, actor_id: uuid.UUID):
    if version.status != VersionStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "version is already published")
    version.status = VersionStatus.PUBLISHED
    version.published_at = utcnow()
    db.add(AuditLog(actor_user_id=actor_id, org_id=version.org_id, action=f"{kind.version.__tablename__}.publish",
                    detail={"version_id": str(version.id), "version": version.version}))
    db.commit()
    return version


def delete_draft(db: Session, kind: VersionedKind, parent, version):
    if version.status != VersionStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "published versions cannot be deleted")
    if len(parent.versions) == 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "cannot delete the only version")
    parent.versions.remove(version)
    db.delete(version)
    db.commit()


def latest_published(db: Session, kind: VersionedKind, parent_id: uuid.UUID, org_id: uuid.UUID):
    return db.scalar(select(kind.version).where(getattr(kind.version, kind.fk) == parent_id,
                                                kind.version.org_id == org_id,
                                                kind.version.status == VersionStatus.PUBLISHED)
                     .order_by(kind.version.version.desc()).limit(1))
