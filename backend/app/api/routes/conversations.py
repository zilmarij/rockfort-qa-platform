import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import RequestContext, org_scope, require, require_any
from app.core.permissions import Perm
from app.db.session import get_db
from app.models import Channel, Conversation, ImportBatch
from app.schemas.conversation import ConversationDetail, ConversationPage, ConversationSummary, ImportBatchOut
from app.services.ingestion.importer import import_file
from app.services.ingestion.parsers import FileFormatError
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/api/conversations", tags=["conversations"])

can_view = require_any(Perm.CONVERSATION_VIEW_ALL, Perm.CONVERSATION_VIEW_OWN)


def _visible(ctx: RequestContext):
    """Base query of conversations this caller may see."""
    q = scoped_select(Conversation, org_scope(ctx))
    if not ctx.can(Perm.CONVERSATION_VIEW_ALL):
        # Support agents: only conversations assigned to them.
        q = q.where(Conversation.agent_id == ctx.user.id)
    return q


def _summary(c: Conversation, cls=ConversationSummary):
    out = cls.model_validate(c)
    out.agent_name = c.agent.full_name if c.agent else None
    return out


@router.post("/import", response_model=ImportBatchOut, status_code=status.HTTP_201_CREATED)
async def import_conversations(
    file: UploadFile = File(...),
    default_channel: Channel | None = Form(default=None,
                                           description="Used for conversations whose file does not state a channel"),
    ctx: RequestContext = Depends(require(Perm.CONVERSATION_UPLOAD)),
    db: Session = Depends(get_db),
):
    data = await file.read()
    try:
        return import_file(db, org_id=org_scope(ctx), uploaded_by=ctx.user.id, filename=file.filename or "upload",
                           data=data, default_channel=default_channel.value if default_channel else None)
    except FileFormatError as e:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e


@router.get("/imports", response_model=list[ImportBatchOut])
def list_imports(ctx: RequestContext = Depends(require(Perm.CONVERSATION_UPLOAD)), db: Session = Depends(get_db)):
    q = scoped_select(ImportBatch, org_scope(ctx)).order_by(ImportBatch.created_at.desc()).limit(50)
    return db.scalars(q).all()


@router.get("", response_model=ConversationPage)
def list_conversations(
    channel: Channel | None = None,
    agent_id: uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    search: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    ctx: RequestContext = Depends(can_view),
    db: Session = Depends(get_db),
):
    q = _visible(ctx)
    if channel:
        q = q.where(Conversation.channel == channel)
    if agent_id:
        q = q.where(Conversation.agent_id == agent_id)
    if date_from:
        q = q.where(Conversation.started_at >= date_from)
    if date_to:
        q = q.where(Conversation.started_at <= date_to)
    if search:
        like = f"%{search}%"
        q = q.where(or_(Conversation.subject.ilike(like), Conversation.external_id.ilike(like),
                        Conversation.customer_name.ilike(like)))

    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(
        q.options(selectinload(Conversation.agent))
        .order_by(Conversation.started_at.desc().nulls_last(), Conversation.created_at.desc())
        .limit(limit).offset(offset)
    ).all()
    return ConversationPage(items=[_summary(c) for c in rows], total=total or 0, limit=limit, offset=offset)


@router.get("/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: uuid.UUID, ctx: RequestContext = Depends(can_view),
                     db: Session = Depends(get_db)):
    c = db.scalar(
        _visible(ctx).where(Conversation.id == conversation_id)
        .options(selectinload(Conversation.messages), selectinload(Conversation.agent))
    )
    if c is None:  # other org OR (agent) not assigned to you: both look like "not found"
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return _summary(c, ConversationDetail)
