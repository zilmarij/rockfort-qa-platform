"""Test setup: in-memory SQLite, two orgs, one user per role in each, one super admin.

Postgres-specific features are not used in step 1, so SQLite keeps tests fast
and dependency-free. Later steps that need Postgres will mark those tests.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from qdrant_client import QdrantClient

from app.ai.embeddings import LocalHashEmbedder, get_embedder
from app.core.permissions import Role
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.models import Organization, User
from app.rag.vector_store import VectorStore, get_vector_store

PASSWORD = "Password123!"
ORG_ROLES = [Role.ORG_ADMIN, Role.QUALITY_MANAGER, Role.REVIEWER, Role.SUPPORT_AGENT]


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = Session()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def data(db_session):
    """Returns {"orgs": {"a": Org, "b": Org}, "users": {("a", Role): User, ..., "super": User}}."""
    orgs = {"a": Organization(name="Acme Retail", slug="acme-retail"),
            "b": Organization(name="Globex Telecom", slug="globex-telecom")}
    db_session.add_all(orgs.values())
    db_session.flush()
    pw = hash_password(PASSWORD)
    users = {}
    for key, org in orgs.items():
        for role in ORG_ROLES:
            u = User(org_id=org.id, email=f"{role.value}@{org.slug}.com", full_name=f"{role.value} {key}",
                     password_hash=pw, role=role)
            users[(key, role)] = u
    users["super"] = User(org_id=None, email="super@qaplatform.dev", full_name="Super", password_hash=pw,
                          role=Role.SUPER_ADMIN)
    db_session.add_all(users.values())
    db_session.commit()
    return {"orgs": orgs, "users": users}


@pytest.fixture()
def embedder():
    return LocalHashEmbedder()


@pytest.fixture()
def store(embedder):
    """In-memory Qdrant: same client API and filtering as the server, no Docker needed."""
    return VectorStore(QdrantClient(":memory:"), "test_chunks", embedder.dim)


@pytest.fixture()
def client(db_session, store, embedder):
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_vector_store] = lambda: store
    app.dependency_overrides[get_embedder] = lambda: embedder
    client_app = app
    with TestClient(client_app) as c:
        c.app_ref = client_app  # lets tests swap a dependency (e.g. a failing embedder)
        yield c


@pytest.fixture()
def auth(client):
    """auth(user) -> headers dict with a bearer token for that user."""

    def _auth(user: User, org_id=None) -> dict:
        r = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        if org_id is not None:
            headers["X-Org-Id"] = str(org_id)
        return headers

    return _auth
