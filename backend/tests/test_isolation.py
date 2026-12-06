"""Organization isolation: a user can never read or change another org's data."""
from sqlalchemy import select

from app.core.permissions import Role
from app.models import AuditLog


def test_list_only_returns_own_org(client, data, auth):
    r = client.get("/api/users", headers=auth(data["users"][("a", Role.ORG_ADMIN)]))
    assert r.status_code == 200
    assert {u["org_id"] for u in r.json()} == {str(data["orgs"]["a"].id)}
    assert len(r.json()) == 4


def test_cross_org_read_is_404_not_403(client, data, auth):
    other = data["users"][("b", Role.REVIEWER)]
    r = client.get(f"/api/users/{other.id}", headers=auth(data["users"][("a", Role.ORG_ADMIN)]))
    assert r.status_code == 404


def test_cross_org_update_is_404_and_changes_nothing(client, data, auth, db_session):
    other = data["users"][("b", Role.REVIEWER)]
    r = client.patch(f"/api/users/{other.id}", json={"is_active": False},
                     headers=auth(data["users"][("a", Role.ORG_ADMIN)]))
    assert r.status_code == 404
    db_session.refresh(other)
    assert other.is_active is True


def test_x_org_id_header_is_ignored_for_regular_users(client, data, auth):
    headers = auth(data["users"][("a", Role.ORG_ADMIN)], org_id=data["orgs"]["b"].id)
    r = client.get("/api/users", headers=headers)
    assert r.status_code == 200
    assert {u["org_id"] for u in r.json()} == {str(data["orgs"]["a"].id)}


def test_created_user_lands_in_callers_org(client, data, auth):
    r = client.post("/api/users", headers=auth(data["users"][("a", Role.ORG_ADMIN)]),
                    json={"email": "New.Reviewer@Acme-Retail.com", "full_name": "New", "password": "Password123!",
                          "role": "reviewer"})
    assert r.status_code == 201
    assert r.json()["org_id"] == str(data["orgs"]["a"].id)
    assert r.json()["email"] == "new.reviewer@acme-retail.com"


def test_duplicate_email_rejected_across_orgs(client, data, auth):
    taken = data["users"][("b", Role.REVIEWER)].email
    r = client.post("/api/users", headers=auth(data["users"][("a", Role.ORG_ADMIN)]),
                    json={"email": taken, "full_name": "Dup", "password": "Password123!", "role": "reviewer"})
    assert r.status_code == 409


def test_super_admin_cross_org_access_is_audited(client, data, auth, db_session):
    org_b = data["orgs"]["b"]
    client.get("/api/users", headers=auth(data["users"]["super"], org_id=org_b.id))
    log = db_session.scalar(select(AuditLog).where(AuditLog.action == "super_admin.org_access"))
    assert log is not None and log.org_id == org_b.id
