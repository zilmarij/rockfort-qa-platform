import pytest

from app.core.permissions import ROLE_PERMISSIONS, Perm, Role, has_permission


# --- the matrix itself -------------------------------------------------------

@pytest.mark.parametrize(
    "role, perm, allowed",
    [
        (Role.ORG_ADMIN, Perm.USER_MANAGE, True),
        (Role.ORG_ADMIN, Perm.REVIEW_WRITE, False),          # configurers don't judge the grader
        (Role.ORG_ADMIN, Perm.DATASET_MANAGE, False),
        (Role.QUALITY_MANAGER, Perm.REVIEW_WRITE, True),
        (Role.QUALITY_MANAGER, Perm.CONFIG_PROMOTE, True),
        (Role.QUALITY_MANAGER, Perm.USER_MANAGE, False),
        (Role.REVIEWER, Perm.REVIEW_WRITE, True),
        (Role.REVIEWER, Perm.CONFIG_PROMOTE, False),         # can test configs, cannot make them live
        (Role.REVIEWER, Perm.EVAL_RUN_BATCH, False),
        (Role.REVIEWER, Perm.COST_READ, False),
        (Role.SUPPORT_AGENT, Perm.CONVERSATION_VIEW_ALL, False),
        (Role.SUPPORT_AGENT, Perm.CONVERSATION_VIEW_OWN, True),
        (Role.SUPPORT_AGENT, Perm.EVAL_VIEW_ALL, False),
        (Role.SUPER_ADMIN, Perm.ORG_MANAGE, True),
        (Role.SUPER_ADMIN, Perm.REVIEW_WRITE, False),
    ],
)
def test_permission_matrix(role, perm, allowed):
    assert has_permission(role, perm) is allowed


def test_only_super_admin_manages_orgs():
    holders = {r for r, perms in ROLE_PERMISSIONS.items() if Perm.ORG_MANAGE in perms}
    assert holders == {Role.SUPER_ADMIN}


# --- enforced at the API -----------------------------------------------------

@pytest.mark.parametrize(
    "role, expected",
    [(Role.ORG_ADMIN, 200), (Role.QUALITY_MANAGER, 403), (Role.REVIEWER, 403), (Role.SUPPORT_AGENT, 403)],
)
def test_user_management_endpoint_by_role(client, data, auth, role, expected):
    r = client.get("/api/users", headers=auth(data["users"][("a", role)]))
    assert r.status_code == expected


@pytest.mark.parametrize("role", [Role.ORG_ADMIN, Role.QUALITY_MANAGER, Role.REVIEWER, Role.SUPPORT_AGENT])
def test_org_endpoints_forbidden_for_org_roles(client, data, auth, role):
    headers = auth(data["users"][("a", role)])
    assert client.get("/api/organizations", headers=headers).status_code == 403
    assert client.post("/api/organizations", json={"name": "Evil", "slug": "evil"}, headers=headers).status_code == 403


def test_super_admin_manages_orgs(client, data, auth):
    headers = auth(data["users"]["super"])
    r = client.post("/api/organizations", json={"name": "Initech", "slug": "initech"}, headers=headers)
    assert r.status_code == 201
    assert len(client.get("/api/organizations", headers=headers).json()) == 3


def test_super_admin_must_pick_org_for_org_endpoints(client, data, auth):
    sa = data["users"]["super"]
    assert client.get("/api/users", headers=auth(sa)).status_code == 400
    r = client.get("/api/users", headers=auth(sa, org_id=data["orgs"]["b"].id))
    assert r.status_code == 200
    assert {u["org_id"] for u in r.json()} == {str(data["orgs"]["b"].id)}


def test_org_admin_cannot_create_super_admin(client, data, auth):
    r = client.post("/api/users", headers=auth(data["users"][("a", Role.ORG_ADMIN)]),
                    json={"email": "x@acme-retail.com", "full_name": "X", "password": "Password123!",
                          "role": "super_admin"})
    assert r.status_code == 403


def test_org_admin_cannot_change_own_role(client, data, auth):
    admin = data["users"][("a", Role.ORG_ADMIN)]
    r = client.patch(f"/api/users/{admin.id}", json={"role": "reviewer"}, headers=auth(admin))
    assert r.status_code == 400
