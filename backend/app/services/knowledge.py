"""Knowledge base: ingest -> chunk -> embed -> index, and org-scoped hybrid retrieval.

Postgres holds documents + chunks (source of truth). Qdrant holds vectors keyed by chunk id.
If embedding fails, the document is kept with status=failed and can be re-indexed later
without re-uploading.
"""
import hashlib
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import Embedder
from app.ai.retry import AIProviderError
from app.models import AuditLog, DocStatus, DocType, KnowledgeChunk, KnowledgeDocument
from app.rag.chunking import chunk_text, embedding_input
from app.rag.extract import extract_text
from app.rag.sparse import sparse_vector
from app.rag.vector_store import PointIn, VectorStore

MAX_DOC_BYTES = 10 * 1024 * 1024
RRF_K = 60  # standard Reciprocal Rank Fusion constant


class DuplicateDocumentError(ValueError):
    def __init__(self, existing: KnowledgeDocument):
        super().__init__(f"identical document already exists: '{existing.title}'")
        self.existing = existing


def index_document(db: Session, store: VectorStore, embedder: Embedder, doc: KnowledgeDocument) -> KnowledgeDocument:
    """(Re)build chunks and vectors for one document. Idempotent."""
    doc.status, doc.error = DocStatus.PROCESSING, None
    if not doc.chunks:
        doc.chunks = [KnowledgeChunk(org_id=doc.org_id, seq=c.seq, section=c.section, text=c.text)
                      for c in chunk_text(doc.text)]
        db.flush()
    doc.chunk_count = len(doc.chunks)
    try:
        inputs = [embedding_input(doc.title, c.section, c.text) for c in doc.chunks]
        vectors = embedder.embed_documents(inputs)
        store.upsert([
            PointIn(chunk_id=c.id, org_id=doc.org_id, document_id=doc.id, doc_type=doc.doc_type.value,
                    dense=v, sparse=sparse_vector(inp))
            for c, v, inp in zip(doc.chunks, vectors, inputs)
        ])
    except AIProviderError as e:
        doc.status, doc.error = DocStatus.FAILED, str(e)[:1000]
    except Exception as e:  # vector store down, etc. Keep the document, mark it failed.
        doc.status, doc.error = DocStatus.FAILED, f"indexing failed: {e}"[:1000]
    else:
        doc.status, doc.embedding_model = DocStatus.READY, embedder.name
    db.commit()
    return doc


def ingest_document(db: Session, store: VectorStore, embedder: Embedder, *, org_id: uuid.UUID,
                    uploaded_by: uuid.UUID | None, filename: str, data: bytes, title: str | None,
                    doc_type: DocType) -> KnowledgeDocument:
    if len(data) > MAX_DOC_BYTES:
        raise ValueError(f"file too large (max {MAX_DOC_BYTES // (1024 * 1024)} MB)")
    text, ext = extract_text(filename, data)
    content_hash = hashlib.sha256(" ".join(text.split()).encode()).hexdigest()

    existing = db.scalar(select(KnowledgeDocument).where(KnowledgeDocument.org_id == org_id,
                                                         KnowledgeDocument.content_hash == content_hash))
    if existing is not None:
        if existing.is_active:
            raise DuplicateDocumentError(existing)
        existing.is_active = True  # re-uploading a removed document restores it...
        existing.doc_type = doc_type  # ...with the title / type given now
        if title:
            existing.title = title.strip()[:300]
        db.add(AuditLog(actor_user_id=uploaded_by, org_id=org_id, action="kb.document.restore",
                        detail={"document_id": str(existing.id)}))
        return index_document(db, store, embedder, existing)

    doc = KnowledgeDocument(
        org_id=org_id, title=(title or filename.rsplit(".", 1)[0]).strip()[:300], doc_type=doc_type,
        filename=filename[:255], file_format=ext, content_hash=content_hash, text=text, uploaded_by=uploaded_by,
    )
    db.add(doc)
    db.flush()
    db.add(AuditLog(actor_user_id=uploaded_by, org_id=org_id, action="kb.document.upload",
                    detail={"document_id": str(doc.id), "filename": filename}))
    return index_document(db, store, embedder, doc)


def deactivate_document(db: Session, store: VectorStore, doc: KnowledgeDocument, actor_id: uuid.UUID) -> None:
    store.delete_document(doc.org_id, doc.id)
    doc.is_active = False
    db.add(AuditLog(actor_user_id=actor_id, org_id=doc.org_id, action="kb.document.deactivate",
                    detail={"document_id": str(doc.id)}))
    db.commit()


@dataclass
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    doc_type: str
    section: str | None
    text: str
    score: float               # fused RRF score (ranking only, not calibrated)
    cosine_score: float | None  # cosine similarity, a usable relevance signal
    keyword_score: float | None


def retrieve(db: Session, store: VectorStore, embedder: Embedder, *, org_id: uuid.UUID, query: str, k: int = 5,
             doc_types: list[str] | None = None) -> list[RetrievedChunk]:
    return retrieve_with_vector(db, store, org_id=org_id, query=query, vector=embedder.embed_query(query), k=k,
                                doc_types=doc_types)


def retrieve_with_vector(db: Session, store: VectorStore, *, org_id: uuid.UUID, query: str, vector: list[float],
                         k: int = 5, doc_types: list[str] | None = None) -> list[RetrievedChunk]:
    """Hybrid search: dense (meaning) + sparse (exact terms), fused with Reciprocal Rank Fusion.

    Fusion is done here rather than inside Qdrant so each result keeps its raw cosine
    score, which the evaluator uses to decide whether evidence is strong enough.
    """
    candidates = max(k * 4, 20)
    dense = store.search_dense(org_id, vector, candidates, doc_types)
    sparse = store.search_sparse(org_id, sparse_vector(query), candidates, doc_types)

    fused: dict[uuid.UUID, float] = {}
    for hits in (dense, sparse):
        for rank, hit in enumerate(hits):
            fused[hit.chunk_id] = fused.get(hit.chunk_id, 0.0) + 1.0 / (RRF_K + rank + 1)
    ranked = sorted(fused, key=fused.get, reverse=True)
    if not ranked:
        return []

    # Defence in depth: re-check every hit against Postgres with the caller's org and
    # only active, ready documents. A wrong payload in Qdrant can never leak another org's text.
    rows = db.execute(
        select(KnowledgeChunk, KnowledgeDocument)
        .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
        .where(KnowledgeChunk.id.in_(ranked), KnowledgeChunk.org_id == org_id, KnowledgeDocument.org_id == org_id,
               KnowledgeDocument.is_active.is_(True), KnowledgeDocument.status == DocStatus.READY)
    ).all()
    by_id = {chunk.id: (chunk, doc) for chunk, doc in rows}
    cosine_scores = {h.chunk_id: h.score for h in dense}
    sparse_scores = {h.chunk_id: h.score for h in sparse}

    out: list[RetrievedChunk] = []
    for cid in ranked:
        if cid not in by_id:
            continue
        chunk, doc = by_id[cid]
        out.append(RetrievedChunk(
            chunk_id=cid, document_id=doc.id, document_title=doc.title, doc_type=doc.doc_type.value,
            section=chunk.section, text=chunk.text, score=round(fused[cid], 6),
            cosine_score=round(cosine_scores[cid], 4) if cid in cosine_scores else None,
            keyword_score=round(sparse_scores[cid], 4) if cid in sparse_scores else None,
        ))
        if len(out) == k:
            break
    return out
