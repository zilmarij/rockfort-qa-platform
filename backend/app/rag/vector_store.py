"""Qdrant access. The ONLY module that talks to Qdrant.

Isolation rule: `search` and `delete_document` take org_id as a required argument
and always add it as a filter, so no code path can query across tenants.
Retrieval results are then re-checked against Postgres (see services/knowledge.retrieve).

Postgres is the source of truth for chunks; Qdrant is a rebuildable index.
Point id == chunk id, so re-indexing is an idempotent upsert.
"""
import uuid
from dataclasses import dataclass
from functools import lru_cache

from qdrant_client import QdrantClient
from qdrant_client import models as qm

from app.core.config import get_settings

DENSE = "dense"
SPARSE = "sparse"


@dataclass
class PointIn:
    chunk_id: uuid.UUID
    org_id: uuid.UUID
    document_id: uuid.UUID
    doc_type: str
    dense: list[float]
    sparse: tuple[list[int], list[float]]


@dataclass
class Hit:
    chunk_id: uuid.UUID
    score: float


class VectorStore:
    def __init__(self, client: QdrantClient, collection: str, dim: int):
        self.client = client
        self.collection = collection
        self.dim = dim
        self._ready = False

    def ensure_collection(self) -> None:
        if self._ready:
            return
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                self.collection,
                vectors_config={DENSE: qm.VectorParams(size=self.dim, distance=qm.Distance.COSINE)},
                sparse_vectors_config={SPARSE: qm.SparseVectorParams(modifier=qm.Modifier.IDF)},
            )
            # is_tenant: Qdrant co-locates each org's points, making org-filtered search fast.
            self.client.create_payload_index(self.collection, "org_id",
                                             qm.KeywordIndexParams(type="keyword", is_tenant=True))
            self.client.create_payload_index(self.collection, "document_id", qm.PayloadSchemaType.KEYWORD)
            self.client.create_payload_index(self.collection, "doc_type", qm.PayloadSchemaType.KEYWORD)
        self._ready = True

    def _searchable(self) -> bool:
        """Reads never create the collection: nothing indexed yet means no results."""
        if not self._ready and not self.client.collection_exists(self.collection):
            return False
        self._ready = True
        return True

    @staticmethod
    def _org_filter(org_id: uuid.UUID, *, doc_types: list[str] | None = None,
                    document_ids: list[uuid.UUID] | None = None) -> qm.Filter:
        must: list = [qm.FieldCondition(key="org_id", match=qm.MatchValue(value=str(org_id)))]
        if doc_types:
            must.append(qm.FieldCondition(key="doc_type", match=qm.MatchAny(any=list(doc_types))))
        if document_ids:
            must.append(qm.FieldCondition(key="document_id", match=qm.MatchAny(any=[str(d) for d in document_ids])))
        return qm.Filter(must=must)

    def upsert(self, points: list[PointIn]) -> None:
        if not points:
            return
        self.ensure_collection()
        self.client.upsert(self.collection, points=[
            qm.PointStruct(
                id=str(p.chunk_id),
                vector={DENSE: p.dense, SPARSE: qm.SparseVector(indices=p.sparse[0], values=p.sparse[1])},
                payload={"org_id": str(p.org_id), "document_id": str(p.document_id), "doc_type": p.doc_type},
            )
            for p in points
        ], wait=True)

    def delete_document(self, org_id: uuid.UUID, document_id: uuid.UUID) -> None:
        if not self._searchable():
            return
        self.client.delete(self.collection, points_selector=qm.FilterSelector(
            filter=self._org_filter(org_id, document_ids=[document_id])), wait=True)

    def set_doc_type(self, org_id: uuid.UUID, document_id: uuid.UUID, doc_type: str) -> None:
        """Update the doc_type payload of all chunks of one document (no re-embedding needed)."""
        if not self._searchable():
            return
        self.client.set_payload(self.collection, payload={"doc_type": doc_type}, wait=True,
                                points=qm.FilterSelector(filter=self._org_filter(org_id, document_ids=[document_id])))

    def search_dense(self, org_id: uuid.UUID, vector: list[float], limit: int,
                     doc_types: list[str] | None = None) -> list[Hit]:
        if not self._searchable():
            return []
        res = self.client.query_points(self.collection, query=vector, using=DENSE, limit=limit,
                                       query_filter=self._org_filter(org_id, doc_types=doc_types))
        return [Hit(uuid.UUID(str(p.id)), p.score) for p in res.points]

    def search_sparse(self, org_id: uuid.UUID, sparse: tuple[list[int], list[float]], limit: int,
                      doc_types: list[str] | None = None) -> list[Hit]:
        if not sparse[0] or not self._searchable():
            return []
        res = self.client.query_points(self.collection,
                                       query=qm.SparseVector(indices=sparse[0], values=sparse[1]),
                                       using=SPARSE, limit=limit,
                                       query_filter=self._org_filter(org_id, doc_types=doc_types))
        return [Hit(uuid.UUID(str(p.id)), p.score) for p in res.points]


@lru_cache
def get_vector_store() -> VectorStore:
    from app.ai.embeddings import get_embedder

    s = get_settings()
    emb = get_embedder()
    # One collection per embedding space: vectors from different models are never mixed.
    collection = f"{s.qdrant_collection_prefix}_{emb.name}".replace("-", "_")
    return VectorStore(QdrantClient(url=s.qdrant_url, timeout=int(s.ai_request_timeout_s)), collection, emb.dim)
