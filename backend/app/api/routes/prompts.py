import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.ai.embeddings import Embedder, get_embedder
from app.api.deps import RequestContext, org_scope, require
from app.rag.vector_store import VectorStore, get_vector_store
from app.core.permissions import Perm
from app.db.session import get_db
from app.models import AuditLog, EvaluationConfig, PromptTemplate
from app.schemas.versioning import (NewVersionRequest, PromptTemplateCreate, PromptTemplateDetail, PromptTemplateOut,
                                    PromptVersionOut, PromptVersionUpdate)
from app.services import versioning as vs
from app.services.tenancy import get_scoped_or_404, scoped_select

router = APIRouter(prefix="/api/prompts", tags=["prompt management"])
K = vs.PROMPTS


def _content(body) -> dict:
    return {"system_prompt": body.system_prompt, "user_template": body.user_template}


@router.get("", response_model=list[PromptTemplateOut])
def list_templates(ctx: RequestContext = Depends(require(Perm.PROMPT_READ)), db: Session = Depends(get_db)):
    rows = db.scalars(scoped_select(PromptTemplate, org_scope(ctx)).order_by(PromptTemplate.name)).all()
    return [vs.summary(r, PromptTemplateOut) for r in rows]


@router.post("", response_model=PromptTemplateDetail, status_code=status.HTTP_201_CREATED)
def create_template(body: PromptTemplateCreate, ctx: RequestContext = Depends(require(Perm.PROMPT_MANAGE)),
                    db: Session = Depends(get_db)):
    content = _content(body)
    parent = vs.create(db, K, org_id=org_scope(ctx), actor_id=ctx.user.id, name=body.name,
                       description=body.description, content=content, change_note=body.change_note)
    return vs.summary(parent, PromptTemplateDetail)


@router.get("/{template_id}", response_model=PromptTemplateDetail)
def get_template(template_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.PROMPT_READ)),
                 db: Session = Depends(get_db)):
    return vs.summary(vs.get_parent_or_404(db, K, template_id, org_scope(ctx)), PromptTemplateDetail)


@router.post("/{template_id}/versions", response_model=PromptVersionOut, status_code=status.HTTP_201_CREATED)
def create_version(template_id: uuid.UUID, body: NewVersionRequest,
                   ctx: RequestContext = Depends(require(Perm.PROMPT_MANAGE)), db: Session = Depends(get_db)):
    parent = vs.get_parent_or_404(db, K, template_id, org_scope(ctx))
    return vs.new_version(db, K, parent, actor_id=ctx.user.id, from_version_id=body.from_version_id,
                          change_note=body.change_note)


@router.put("/{template_id}/versions/{version_id}", response_model=PromptVersionOut)
def update_version(template_id: uuid.UUID, version_id: uuid.UUID, body: PromptVersionUpdate,
                   ctx: RequestContext = Depends(require(Perm.PROMPT_MANAGE)), db: Session = Depends(get_db)):
    version = vs.get_version_or_404(db, K, template_id, version_id, org_scope(ctx))
    content = _content(body)
    return vs.update_draft(db, K, version, content=content, change_note=body.change_note)


@router.post("/{template_id}/versions/{version_id}/publish", response_model=PromptVersionOut)
def publish_version(template_id: uuid.UUID, version_id: uuid.UUID,
                    ctx: RequestContext = Depends(require(Perm.PROMPT_MANAGE)), db: Session = Depends(get_db)):
    return vs.publish(db, K, vs.get_version_or_404(db, K, template_id, version_id, org_scope(ctx)), actor_id=ctx.user.id)


@router.delete("/{template_id}/versions/{version_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_version(template_id: uuid.UUID, version_id: uuid.UUID,
                   ctx: RequestContext = Depends(require(Perm.PROMPT_MANAGE)), db: Session = Depends(get_db)):
    parent = vs.get_parent_or_404(db, K, template_id, org_scope(ctx))
    vs.delete_draft(db, K, parent, vs.get_version_or_404(db, K, template_id, version_id, org_scope(ctx)))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class PromptTestRequest(BaseModel):
    conversation_id: uuid.UUID
    config_id: uuid.UUID


@router.post("/{template_id}/versions/{version_id}/test")
def test_version(template_id: uuid.UUID, version_id: uuid.UUID, body: PromptTestRequest,
                 ctx: RequestContext = Depends(require(Perm.PROMPT_READ, Perm.PLAYGROUND_USE)),
                 db: Session = Depends(get_db), store: VectorStore = Depends(get_vector_store),
                 embedder: Embedder = Depends(get_embedder)):
    """Try a prompt version (drafts too) on one conversation with a config's model and criteria.
    Returns the result and the exact rendered prompt. Nothing is stored as an evaluation."""
    from app.evaluation.dry_run import test_prompt
    org_id = org_scope(ctx)
    version = vs.get_version_or_404(db, K, template_id, version_id, org_id)
    cfg = get_scoped_or_404(db, EvaluationConfig, body.config_id, org_id)
    try:
        result = test_prompt(db, store, embedder, org_id=org_id, prompt=version, conversation_id=body.conversation_id,
                             config=cfg)
    except ValueError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    db.add(AuditLog(actor_user_id=ctx.user.id, org_id=org_id, action="prompt.test",
                    detail={"version_id": str(version_id), "config_id": str(cfg.id), "model": cfg.model}))
    db.commit()
    return result
