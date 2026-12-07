import uuid
from pathlib import Path

import pytest

from app.ai.embeddings import get_embedder
from app.ai.retry import AIProviderError
from app.core.permissions import Role
from app.models import KnowledgeChunk
from app.rag.vector_store import PointIn
from app.services.knowledge import retrieve

KB = Path(__file__).resolve().parent.parent / "sample_data" / "knowledge" / "acme-retail"
DOCS = [("refund_policy.md", "refund_guideline"), ("shipping_and_delivery.md", "policy"),
        ("goodwill_and_discounts.md", "policy"), ("warranty_faq.md", "faq")]


def _upload(client, headers, name, data, doc_type="policy", title=None):
    form = {"doc_type": doc_type}
    if title:
        form["title"] = title
    return client.post("/api/knowledge/documents", headers=headers, files={"file": (name, data)}, data=form)


@pytest.fixture()
def qm_a(data, auth):
    return auth(data["users"][("a", Role.QUALITY_MANAGER)])


@pytest.fixture()
def acme_kb(client, qm_a):
    docs = {}
    for name, doc_type in DOCS:
        r = _upload(client, qm_a, name, (KB / name).read_bytes(), doc_type)
        assert r.status_code == 201, r.text
        docs[name] = r.json()
    return docs


def _search(client, headers, query, **kw):
    r = client.post("/api/knowledge/search", headers=headers, json={"query": query, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_upload_extracts_chunks_and_indexes(client, qm_a, acme_kb):
    refund = acme_kb["refund_policy.md"]
    assert refund["status"] == "ready" and refund["chunk_count"] >= 4
    assert refund["title"] == "refund_policy" and refund["embedding_model"] == "local-384"
    detail = client.get(f"/api/knowledge/documents/{refund['id']}", headers=qm_a).json()
    assert "Acme Retail Refund Policy > Refund timelines" in {c["section"] for c in detail["chunks"]}


def test_search_finds_the_right_policy_section(client, qm_a, acme_kb):
    top = _search(client, qm_a, "When are approved refunds issued to the original payment method?")[0]
    assert top["section"].endswith("Refund timelines")
    assert top["cosine_score"] is not None and top["keyword_score"] is not None


def test_search_filter_by_doc_type(client, qm_a, acme_kb):
    results = _search(client, qm_a, "warranty refund delivery discount", k=10, doc_types=["faq"])
    assert results and {r["doc_type"] for r in results} == {"faq"}


def test_duplicate_upload_is_409(client, qm_a, acme_kb):
    r = _upload(client, qm_a, "copy.md", (KB / "refund_policy.md").read_bytes())
    assert r.status_code == 409


def test_bad_file_is_400(client, qm_a):
    assert _upload(client, qm_a, "virus.exe", b"MZ....").status_code == 400


@pytest.mark.parametrize("role, upload, read", [
    (Role.ORG_ADMIN, 201, 200), (Role.REVIEWER, 403, 200), (Role.SUPPORT_AGENT, 403, 403),
])
def test_kb_permissions(client, data, auth, role, upload, read):
    h = auth(data["users"][("a", role)])
    assert _upload(client, h, "faq.md", (KB / "warranty_faq.md").read_bytes(), "faq").status_code == upload
    assert client.get("/api/knowledge/documents", headers=h).status_code == read
    assert client.post("/api/knowledge/search", headers=h, json={"query": "warranty"}).status_code == read


def test_deactivated_document_leaves_search_but_keeps_chunks(client, qm_a, acme_kb):
    doc_id = acme_kb["warranty_faq.md"]["id"]
    assert client.delete(f"/api/knowledge/documents/{doc_id}", headers=qm_a).status_code == 204
    results = _search(client, qm_a, "12-month manufacturer warranty serial number pickup", k=10)
    assert doc_id not in {r["document_id"] for r in results}
    detail = client.get(f"/api/knowledge/documents/{doc_id}", headers=qm_a).json()
    assert detail["is_active"] is False and detail["chunks"]           # citations still resolvable
    assert doc_id not in {d["id"] for d in client.get("/api/knowledge/documents", headers=qm_a).json()}
    # re-uploading the same file restores it instead of failing as a duplicate
    r = _upload(client, qm_a, "warranty_faq.md", (KB / "warranty_faq.md").read_bytes(), "faq")
    assert r.status_code == 201 and r.json()["id"] == doc_id and r.json()["is_active"] is True


def test_embedding_failure_keeps_document_and_reindex_recovers(client, qm_a, embedder):
    class Down:
        name, dim = embedder.name, embedder.dim

        def embed_documents(self, texts):
            raise AIProviderError("Gemini embedding error 429: quota exceeded", retryable=True, status=429)

        embed_query = embed_documents

    client.app_ref.dependency_overrides[get_embedder] = lambda: Down()
    r = _upload(client, qm_a, "refund_policy.md", (KB / "refund_policy.md").read_bytes())
    assert r.status_code == 201
    assert r.json()["status"] == "failed" and "429" in r.json()["error"]
    assert client.post("/api/knowledge/search", headers=qm_a, json={"query": "refund"}).status_code == 503

    client.app_ref.dependency_overrides[get_embedder] = lambda: embedder
    r = client.post(f"/api/knowledge/documents/{r.json()['id']}/reindex", headers=qm_a)
    assert r.json()["status"] == "ready"
    assert _search(client, qm_a, "refund timelines original payment method")


# ------------------------------------------------------------------ isolation

def test_org_cannot_retrieve_other_orgs_documents(client, data, auth, qm_a, acme_kb):
    qm_b = auth(data["users"][("b", Role.QUALITY_MANAGER)])
    _upload(client, qm_b, "globex.md",
            b"# Globex Billing Policy\n\nDisputed mobile bills are reviewed within 10 business days.", "policy")
    acme_ids = {d["id"] for d in acme_kb.values()}

    # Org B asks Acme's exact question: nothing of Acme's may come back.
    results = _search(client, qm_b, "When are approved refunds issued to the original payment method?", k=20)
    assert results and not ({r["document_id"] for r in results} & acme_ids)
    # Direct document access is 404, not 403.
    assert client.get(f"/api/knowledge/documents/{next(iter(acme_ids))}", headers=qm_b).status_code == 404


def test_poisoned_vector_payload_cannot_leak(client, data, auth, qm_a, acme_kb, db_session, store, embedder):
    """Even if Qdrant held a point labelled with org B's id but pointing at an Acme chunk,
    the Postgres re-check drops it."""
    org_b = data["orgs"]["b"]
    acme_chunk = db_session.query(KnowledgeChunk).first()
    text = "When are approved refunds issued to the original payment method?"
    store.upsert([PointIn(chunk_id=acme_chunk.id, org_id=org_b.id, document_id=uuid.uuid4(), doc_type="policy",
                          dense=embedder.embed_query(text), sparse=([1], [1.0]))])
    leaked = retrieve(db_session, store, embedder, org_id=org_b.id, query=text, k=10)
    assert all(r.chunk_id != acme_chunk.id for r in leaked)
