import json
from pathlib import Path

import pytest

from app.core.permissions import Role

SAMPLES = Path(__file__).resolve().parent.parent / "sample_data" / "conversations"


def _upload(client, headers, name: str, content: str | bytes, **form):
    data = content.encode() if isinstance(content, str) else content
    return client.post("/api/conversations/import", headers=headers, files={"file": (name, data)}, data=form)


def _conv(agent_email=None, ext_id="T-1", text="Hello", channel="chat"):
    return {"external_id": ext_id, "channel": channel, "agent_email": agent_email,
            "messages": [{"speaker": "customer", "text": "Question?"}, {"speaker": "agent", "text": text}]}


@pytest.fixture()
def qm_a(data, auth):
    return auth(data["users"][("a", Role.QUALITY_MANAGER)])


@pytest.mark.parametrize("filename, expected", [
    ("acme_chats.json", 2), ("acme_calls.csv", 2), ("acme_emails.txt", 2),
])
def test_sample_files_import(client, qm_a, filename, expected):
    r = _upload(client, qm_a, filename, (SAMPLES / filename).read_bytes())
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["imported"] == expected and body["failed"] == 0


def test_reimport_is_deduplicated(client, qm_a):
    content = (SAMPLES / "acme_chats.json").read_bytes()
    _upload(client, qm_a, "a.json", content)
    r = _upload(client, qm_a, "again.json", content)
    assert r.json()["imported"] == 0 and r.json()["duplicates"] == 2


def test_one_bad_conversation_does_not_block_the_file(client, qm_a):
    bad = _conv(ext_id="T-2")
    bad["messages"][0]["speaker"] = "manager"
    r = _upload(client, qm_a, "mixed.json", json.dumps([_conv(ext_id="T-1"), bad]))
    body = r.json()
    assert body["imported"] == 1 and body["failed"] == 1
    assert body["errors"][0]["external_id"] == "T-2"
    assert "unknown speaker" in body["errors"][0]["error"]


def test_whole_file_errors_return_400(client, qm_a):
    assert _upload(client, qm_a, "x.pdf", "data").status_code == 400
    assert _upload(client, qm_a, "x.json", "{broken").status_code == 400
    assert _upload(client, qm_a, "x.json", b"\xff\xfe\x00bad").status_code == 400


def test_agent_linked_only_within_same_org(client, data, qm_a):
    own_agent = data["users"][("a", Role.SUPPORT_AGENT)]
    other_org_agent = data["users"][("b", Role.SUPPORT_AGENT)]
    r = _upload(client, qm_a, "agents.json", json.dumps([
        _conv(agent_email=own_agent.email.upper(), ext_id="T-1"),
        _conv(agent_email=other_org_agent.email, ext_id="T-2", text="Different"),
    ]))
    assert r.json()["imported"] == 2
    items = {c["external_id"]: c for c in client.get("/api/conversations", headers=qm_a).json()["items"]}
    assert items["T-1"]["agent_id"] == str(own_agent.id)
    assert items["T-2"]["agent_id"] is None                     # never linked to another tenant's user
    assert items["T-2"]["agent_ref"] == other_org_agent.email
    assert any("not a support agent" in w["warning"] for w in r.json()["warnings"])


def test_default_channel_for_txt_without_header(client, qm_a):
    r = _upload(client, qm_a, "call.txt", "Agent: Hello, Acme Retail.\nCustomer: Hi, where is my order?",
                default_channel="phone")
    assert r.json()["imported"] == 1
    assert client.get("/api/conversations", headers=qm_a).json()["items"][0]["channel"] == "phone"


@pytest.mark.parametrize("role", [Role.REVIEWER, Role.SUPPORT_AGENT])
def test_upload_forbidden_for_roles_without_permission(client, data, auth, role):
    r = _upload(client, auth(data["users"][("a", role)]), "x.json", json.dumps(_conv()))
    assert r.status_code == 403


def test_support_agent_sees_only_assigned_conversations(client, data, auth, qm_a):
    agent = data["users"][("a", Role.SUPPORT_AGENT)]
    _upload(client, qm_a, "c.json", json.dumps([
        _conv(agent_email=agent.email, ext_id="MINE"),
        _conv(agent_email=None, ext_id="NOT-MINE", text="Other"),
    ]))
    all_items = client.get("/api/conversations", headers=qm_a).json()["items"]
    not_mine = next(c for c in all_items if c["external_id"] == "NOT-MINE")

    agent_h = auth(agent)
    listed = client.get("/api/conversations", headers=agent_h).json()
    assert [c["external_id"] for c in listed["items"]] == ["MINE"] and listed["total"] == 1
    assert client.get(f"/api/conversations/{not_mine['id']}", headers=agent_h).status_code == 404


def test_reviewer_can_view_detail_with_ordered_messages(client, data, auth, qm_a):
    _upload(client, qm_a, "acme_emails.txt", (SAMPLES / "acme_emails.txt").read_bytes())
    reviewer = auth(data["users"][("a", Role.REVIEWER)])
    conv_id = client.get("/api/conversations?search=ACME-EMAIL-3001", headers=reviewer).json()["items"][0]["id"]
    detail = client.get(f"/api/conversations/{conv_id}", headers=reviewer).json()
    assert [m["seq"] for m in detail["messages"]] == [0, 1]
    assert detail["messages"][1]["speaker_role"] == "agent"


def test_other_org_cannot_see_conversations(client, data, auth, qm_a):
    _upload(client, qm_a, "acme_chats.json", (SAMPLES / "acme_chats.json").read_bytes())
    conv_id = client.get("/api/conversations", headers=qm_a).json()["items"][0]["id"]
    org_b = auth(data["users"][("b", Role.QUALITY_MANAGER)])
    assert client.get("/api/conversations", headers=org_b).json()["total"] == 0
    assert client.get(f"/api/conversations/{conv_id}", headers=org_b).status_code == 404


def test_filters_and_pagination(client, qm_a):
    for name in ("acme_chats.json", "acme_calls.csv", "acme_emails.txt"):
        _upload(client, qm_a, name, (SAMPLES / name).read_bytes())
    assert client.get("/api/conversations?channel=phone", headers=qm_a).json()["total"] == 2
    page = client.get("/api/conversations?limit=4&offset=4", headers=qm_a).json()
    assert page["total"] == 6 and len(page["items"]) == 2
    assert client.get("/api/conversations?date_from=2026-11-24T00:00:00Z", headers=qm_a).json()["total"] == 2


def test_import_history(client, qm_a):
    _upload(client, qm_a, "acme_calls.csv", (SAMPLES / "acme_calls.csv").read_bytes())
    history = client.get("/api/conversations/imports", headers=qm_a).json()
    assert history[0]["filename"] == "acme_calls.csv" and history[0]["source_format"] == "csv"


def test_json_content_in_a_txt_file_is_detected(client, qm_a):
    r = _upload(client, qm_a, "renamed.txt", json.dumps(_conv(ext_id="TXT-JSON")))
    body = r.json()
    assert r.status_code == 201 and body["imported"] == 1 and body["source_format"] == "json"
    assert "contains JSON" in body["warnings"][0]["warning"]
