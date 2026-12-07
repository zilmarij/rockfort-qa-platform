"""Stages 'queries', 'retrieve' and 'evidence'.

queries : one query per exchange (customer turn(s) + the agent reply). Every turn is used.
retrieve: all queries embedded in ONE batched call, then org-filtered hybrid search per query.
evidence: dedupe, drop weak matches (cosine below the floor), rank by best cosine, keep the top N.
"""
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.ai.embeddings import Embedder
from app.models import Message, SpeakerRole
from app.rag.vector_store import VectorStore
from app.services.knowledge import RetrievedChunk, retrieve_with_vector

MAX_QUERY_CHARS = 1500


def build_queries(messages: list[Message]) -> list[str]:
    queries, pending_customer = [], []
    for m in messages:
        if m.speaker_role == SpeakerRole.AGENT:
            queries.append(" ".join(pending_customer + [m.text])[:MAX_QUERY_CHARS])
            pending_customer = []
        elif m.speaker_role == SpeakerRole.CUSTOMER:
            pending_customer.append(m.text)
    if pending_customer:  # conversation ended on the customer
        queries.append(" ".join(pending_customer)[:MAX_QUERY_CHARS])
    return [q for q in queries if q.strip()]


@dataclass
class EvidenceItem:
    label: str               # C1, C2, ...
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    section: str | None
    text: str
    cosine: float
    matched_queries: int     # how many exchange queries found this chunk

    def as_dict(self) -> dict:
        return {"id": self.label, "chunk_id": str(self.chunk_id), "document_id": str(self.document_id),
                "title": self.document_title, "section": self.section, "text": self.text,
                "cosine": self.cosine, "matched_queries": self.matched_queries}


def gather_evidence(db: Session, store: VectorStore, embedder: Embedder, *, org_id: uuid.UUID, queries: list[str],
                    per_query_k: int, max_chunks: int, cosine_floor: float) -> tuple[list[EvidenceItem], dict]:
    """Returns (evidence, stats). stats explains what was kept and dropped (stored in the execution trace)."""
    if not queries:
        return [], {"queries": 0, "candidates": 0, "below_floor": 0, "kept": 0}
    vectors = embedder.embed_queries(queries)
    best: dict[uuid.UUID, RetrievedChunk] = {}
    hits: dict[uuid.UUID, int] = {}
    below_floor: set[uuid.UUID] = set()
    for q, v in zip(queries, vectors):
        for r in retrieve_with_vector(db, store, org_id=org_id, query=q, vector=v, k=per_query_k):
            if r.cosine_score is None or r.cosine_score < cosine_floor:
                below_floor.add(r.chunk_id)
                continue
            hits[r.chunk_id] = hits.get(r.chunk_id, 0) + 1
            if r.chunk_id not in best or r.cosine_score > best[r.chunk_id].cosine_score:
                best[r.chunk_id] = r
    ranked = sorted(best.values(), key=lambda r: r.cosine_score, reverse=True)[:max_chunks]
    evidence = [EvidenceItem(f"C{i + 1}", r.chunk_id, r.document_id, r.document_title, r.section, r.text,
                             r.cosine_score, hits[r.chunk_id]) for i, r in enumerate(ranked)]
    stats = {"queries": len(queries), "candidates": len(best) + len(below_floor - set(best)),
             "below_floor": len(below_floor - set(best)), "kept": len(evidence), "cosine_floor": cosine_floor,
             "max_chunks": max_chunks}
    return evidence, stats
