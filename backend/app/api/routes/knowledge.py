import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy.orm import Session, selectinload

from app.ai.embeddings import Embedder, get_embedder
from app.ai.retry import AIProviderError
from app.api.deps import RequestContext, org_scope, require
from app.core.permissions import Perm
from app.db.session import get_db
from app.models import DocType, KnowledgeDocument
from app.rag.extract import ExtractionError
from app.rag.vector_store import VectorStore, get_vector_store
from app.schemas.knowledge import (KnowledgeDocumentDetail, KnowledgeDocumentOut, SearchRequest,
                                   SearchResult)
from app.services import knowledge as kb
from app.services.tenancy import get_scoped_or_404, scoped_select

router = APIRouter(prefix="/api/knowledge", tags=["knowledge base"])


@router.post("/documents", response_model=KnowledgeDocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    doc_type: DocType = Form(...),
    title: str | None = Form(default=None, max_length=300),
    ctx: RequestContext = Depends(require(Perm.KB_MANAGE)),
    db: Session = Depends(get_db),
    store: VectorStore = Depends(get_vector_store),
    embedder: Embedder = Depends(get_embedder),
):
    """Upload + extract + chunk + embed. If embedding fails the document is still saved with
    status=failed and can be retried via /reindex."""
    data = await file.read()
    try:
        return kb.ingest_document(db, store, embedder, org_id=org_scope(ctx), uploaded_by=ctx.user.id,
                                  filename=file.filename or "document.txt", data=data, title=title, doc_type=doc_type)
    except kb.DuplicateDocumentError as e:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    except (ExtractionError, ValueError) as e:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e


@router.get("/documents", response_model=list[KnowledgeDocumentOut])
def list_documents(doc_type: DocType | None = None, include_inactive: bool = False,
                   ctx: RequestContext = Depends(require(Perm.KB_READ)), db: Session = Depends(get_db)):
    q = scoped_select(KnowledgeDocument, org_scope(ctx))
    if doc_type:
        q = q.where(KnowledgeDocument.doc_type == doc_type)
    if not include_inactive:
        q = q.where(KnowledgeDocument.is_active.is_(True))
    return db.scalars(q.order_by(KnowledgeDocument.created_at.desc())).all()


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentDetail)
def get_document(document_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.KB_READ)),
                 db: Session = Depends(get_db)):
    doc = db.scalar(scoped_select(KnowledgeDocument, org_scope(ctx))
                    .where(KnowledgeDocument.id == document_id).options(selectinload(KnowledgeDocument.chunks)))
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "KnowledgeDocument not found")
    return doc


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_document(document_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.KB_MANAGE)),
                        db: Session = Depends(get_db), store: VectorStore = Depends(get_vector_store)):
    """Soft delete: removed from search, kept in the database so past citations still resolve."""
    doc = get_scoped_or_404(db, KnowledgeDocument, document_id, org_scope(ctx))
    if doc.is_active:
        kb.deactivate_document(db, store, doc, ctx.user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/documents/{document_id}/reindex", response_model=KnowledgeDocumentOut)
def reindex_document(document_id: uuid.UUID, ctx: RequestContext = Depends(require(Perm.KB_MANAGE)),
                     db: Session = Depends(get_db), store: VectorStore = Depends(get_vector_store),
                     embedder: Embedder = Depends(get_embedder)):
    doc = get_scoped_or_404(db, KnowledgeDocument, document_id, org_scope(ctx))
    if not doc.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Document is inactive")
    return kb.index_document(db, store, embedder, doc)


@router.post("/search", response_model=list[SearchResult])
def search(body: SearchRequest, ctx: RequestContext = Depends(require(Perm.KB_READ)),
           db: Session = Depends(get_db), store: VectorStore = Depends(get_vector_store),
           embedder: Embedder = Depends(get_embedder)):
    """The same retrieval the evaluator uses, exposed for inspection."""
    try:
        results = kb.retrieve(db, store, embedder, org_id=org_scope(ctx), query=body.query, k=body.k,
                              doc_types=[d.value for d in body.doc_types] if body.doc_types else None)
    except AIProviderError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"Embedding service unavailable: {e}") from e
    return [SearchResult(**r.__dict__) for r in results]
