"""Prompt and criteria versioning: drafts are editable, published versions are frozen."""
import pytest

from app.core.permissions import Role
from app.evaluation.default_prompts import DEFAULT_SYSTEM_PROMPT, DEFAULT_USER_TEMPLATE
from app.models import CriteriaSetVersion, ImmutableVersionError, PromptVersion


def criterion(key="accuracy", **over):
    base = {"key": key, "name": key.title(), "description": "Agent gives correct information.",
            "type": "content", "weight": 30, "pass_score": 3}
    return {**base, **over}


CRITERIA = {
    "name": "Retail QA", "pass_threshold": 70,
    "criteria": [
        criterion("accuracy"),
        criterion("identity_verification", type="conduct", weight=15, pass_score=4, mandatory=True,
                  rule="Confirm order number and registered email before discussing the order.",
                  source="Handling Standards > Identity verification"),
    ],
}
PROMPT = {"name": "Default evaluator", "system_prompt": DEFAULT_SYSTEM_PROMPT, "user_template": DEFAULT_USER_TEMPLATE}


@pytest.fixture()
def qm(data, auth):
    return auth(data["users"][("a", Role.QUALITY_MANAGER)])


def _v(detail, n):
    return next(v for v in detail["versions"] if v["version"] == n)


# ------------------------------------------------------------------ criteria lifecycle

def test_criteria_draft_publish_new_version_flow(client, qm):
    r = client.post("/api/criteria-sets", headers=qm, json=CRITERIA)
    assert r.status_code == 201, r.text
    s = r.json()
    v1 = _v(s, 1)
    assert v1["status"] == "draft" and s["has_draft"] and s["latest_published_version"] is None
    assert v1["criteria"][0]["channels"] == ["chat", "email", "phone"]  # default: all channels
    assert v1["criteria"][1]["source"] == "Handling Standards > Identity verification"

    base = f"/api/criteria-sets/{s['id']}/versions"
    edited = {**CRITERIA, "pass_threshold": 75}
    assert client.put(f"{base}/{v1['id']}", headers=qm, json=edited).json()["pass_threshold"] == 75
    assert client.post(f"{base}/{v1['id']}/publish", headers=qm).json()["status"] == "published"

    # published = frozen
    assert client.put(f"{base}/{v1['id']}", headers=qm, json=CRITERIA).status_code == 409
    assert client.delete(f"{base}/{v1['id']}", headers=qm).status_code == 409
    assert client.post(f"{base}/{v1['id']}/publish", headers=qm).status_code == 409

    # new version copies v1, is editable, and does not touch v1
    v2 = client.post(base, headers=qm, json={"change_note": "stricter verification"}).json()
    assert v2["version"] == 2 and v2["status"] == "draft" and v2["pass_threshold"] == 75
    assert client.post(base, headers=qm, json={}).status_code == 409          # only one draft at a time
    client.put(f"{base}/{v2['id']}", headers=qm, json={**edited, "pass_threshold": 80})
    detail = client.get(f"/api/criteria-sets/{s['id']}", headers=qm).json()
    assert _v(detail, 1)["pass_threshold"] == 75 and _v(detail, 2)["pass_threshold"] == 80
    assert detail["latest_published_version"] == 1 and detail["has_draft"]


@pytest.mark.parametrize("bad, fragment", [
    ({**CRITERIA, "criteria": [criterion("tone"), criterion("tone")]}, "duplicate criterion keys"),
    ({**CRITERIA, "criteria": [criterion("Bad Key")]}, "pattern"),
    ({**CRITERIA, "criteria": [criterion(weight=0)]}, "greater than 0"),
    ({**CRITERIA, "criteria": [criterion(pass_score=6)]}, "less than or equal to 5"),
    ({**CRITERIA, "criteria": [criterion(channels=[])]}, "at least one channel"),
    ({**CRITERIA, "criteria": []}, "at least 1"),
])
def test_criteria_validation(client, qm, bad, fragment):
    r = client.post("/api/criteria-sets", headers=qm, json=bad)
    assert r.status_code == 422 and fragment in r.text


# ------------------------------------------------------------------ prompts lifecycle

def test_prompt_versioning_flow(client, qm):
    t = client.post("/api/prompts", headers=qm, json=PROMPT).json()
    base = f"/api/prompts/{t['id']}/versions"
    v1 = _v(t, 1)
    client.post(f"{base}/{v1['id']}/publish", headers=qm)
    assert client.put(f"{base}/{v1['id']}", headers=qm, json=PROMPT).status_code == 409

    v2 = client.post(base, headers=qm, json={"from_version_id": v1["id"]}).json()
    changed = {**PROMPT, "system_prompt": DEFAULT_SYSTEM_PROMPT + "\nBe extra strict about refunds."}
    assert client.put(f"{base}/{v2['id']}", headers=qm, json=changed).status_code == 200
    detail = client.get(f"/api/prompts/{t['id']}", headers=qm).json()
    assert _v(detail, 1)["system_prompt"] == DEFAULT_SYSTEM_PROMPT
    assert _v(detail, 2)["system_prompt"].endswith("strict about refunds.")
    # drafts can be deleted, but not the only version
    assert client.delete(f"{base}/{v2['id']}", headers=qm).status_code == 204


@pytest.mark.parametrize("override, fragment", [
    ({"user_template": "Evaluate {{criteria}} and {{transcript}} please"}, "{{evidence}}"),
    ({"user_template": DEFAULT_USER_TEMPLATE + " {{secret_key}}"}, "unknown placeholders"),
    ({"system_prompt": DEFAULT_SYSTEM_PROMPT + " {{transcript}}"}, "not allowed in system_prompt"),
])
def test_prompt_validation(client, qm, override, fragment):
    r = client.post("/api/prompts", headers=qm, json={**PROMPT, **override})
    assert r.status_code == 422 and fragment in r.text


def test_duplicate_names_rejected(client, qm):
    client.post("/api/prompts", headers=qm, json=PROMPT)
    assert client.post("/api/prompts", headers=qm, json=PROMPT).status_code == 409


# ------------------------------------------------------------------ immutability at the ORM level

def test_orm_guard_blocks_editing_published_versions(client, qm, db_session):
    t = client.post("/api/prompts", headers=qm, json=PROMPT).json()
    client.post(f"/api/prompts/{t['id']}/versions/{_v(t, 1)['id']}/publish", headers=qm)
    c = client.post("/api/criteria-sets", headers=qm, json=CRITERIA).json()
    client.post(f"/api/criteria-sets/{c['id']}/versions/{_v(c, 1)['id']}/publish", headers=qm)
    db_session.expire_all()

    pv = db_session.query(PromptVersion).one()
    pv.system_prompt = "tampered"
    with pytest.raises(ImmutableVersionError):
        db_session.flush()
    db_session.rollback()

    cv = db_session.query(CriteriaSetVersion).one()
    cv.status = "draft"
    with pytest.raises(ImmutableVersionError):
        db_session.flush()
    db_session.rollback()

    with pytest.raises(ImmutableVersionError):
        db_session.delete(db_session.query(CriteriaSetVersion).one())
        db_session.flush()
    db_session.rollback()


# ------------------------------------------------------------------ permissions + isolation

@pytest.mark.parametrize("role, write, read", [
    (Role.ORG_ADMIN, 201, 200), (Role.REVIEWER, 403, 200), (Role.SUPPORT_AGENT, 403, 403),
])
def test_permissions(client, data, auth, role, write, read):
    h = auth(data["users"][("a", role)])
    assert client.post("/api/criteria-sets", headers=h, json=CRITERIA).status_code == write
    assert client.post("/api/prompts", headers=h, json=PROMPT).status_code == write
    assert client.get("/api/criteria-sets", headers=h).status_code == read
    assert client.get("/api/prompts", headers=h).status_code == read


def test_other_org_cannot_see_or_edit(client, data, auth, qm):
    c = client.post("/api/criteria-sets", headers=qm, json=CRITERIA).json()
    qm_b = auth(data["users"][("b", Role.QUALITY_MANAGER)])
    assert client.get("/api/criteria-sets", headers=qm_b).json() == []
    assert client.get(f"/api/criteria-sets/{c['id']}", headers=qm_b).status_code == 404
    assert client.put(f"/api/criteria-sets/{c['id']}/versions/{_v(c, 1)['id']}", headers=qm_b,
                      json=CRITERIA).status_code == 404


def test_prompt_draft_can_be_tested_without_saving(client, data, auth):
    from app.models import Evaluation
    from tests.test_evaluations_api import SAMPLES
    import json as _json
    qm = auth(data["users"][("a", Role.QUALITY_MANAGER)])
    client.post("/api/conversations/import", headers=qm,
                files={"file": ("c.json", (SAMPLES / "conversations" / "acme_chats.json").read_bytes())})
    conv_id = client.get("/api/conversations", headers=qm).json()["items"][0]["id"]
    crit = client.post("/api/criteria-sets", headers=qm,
                       json=_json.loads((SAMPLES / "criteria" / "retail_qa.json").read_text())).json()
    client.post(f"/api/criteria-sets/{crit['id']}/versions/{_v(crit, 1)['id']}/publish", headers=qm)
    t = client.post("/api/prompts", headers=qm, json=PROMPT).json()
    client.post(f"/api/prompts/{t['id']}/versions/{_v(t, 1)['id']}/publish", headers=qm)
    cfg = client.post("/api/evaluation-configs", headers=qm, json={
        "name": "Strict", "provider": "mock", "model": "mock-strict", "prompt_version_id": _v(t, 1)["id"],
        "criteria_version_id": _v(crit, 1)["id"]}).json()
    draft = client.post(f"/api/prompts/{t['id']}/versions", headers=qm, json={}).json()
    client.put(f"/api/prompts/{t['id']}/versions/{draft['id']}", headers=qm,
               json={**PROMPT, "system_prompt": DEFAULT_SYSTEM_PROMPT + "\nDRAFT MARKER"})
    r = client.post(f"/api/prompts/{t['id']}/versions/{draft['id']}/test", headers=qm,
                    json={"conversation_id": conv_id, "config_id": cfg["id"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "DRAFT MARKER" in body["rendered_system"] and "<transcript>" in body["rendered_user"]
    assert body["criterion_results"] and "overall_score" in body
    from sqlalchemy import select as _select
    assert client.get("/api/evaluations?purpose=playground", headers=qm).json()["total"] == 0
    assert client.get("/api/evaluations", headers=qm).json()["total"] == 0
