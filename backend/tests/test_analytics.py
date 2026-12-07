"""Dashboard and analytics: correct counts, production-only numbers, filters, role-aware views, isolation."""
import pytest

from app.core.permissions import Role
from tests.test_evaluations_api import _eval_detail, _evaluate, inline, qa, qm  # noqa: F401 (fixtures)


@pytest.fixture()
def seeded(client, qm, qa, data, auth):
    """3 production evaluations (1 approved, 1 rejected, 1 pending) + playground noise that must NOT count."""
    reviewer = auth(data["users"][("a", Role.REVIEWER)])
    evs = [_eval_detail(client, qm, _evaluate(client, qm, qa["convs"][x], qa["strict"]))
           for x in ("ACME-CHAT-1002", "ACME-CHAT-1001", "ACME-CALL-2001")]
    client.post(f"/api/evaluations/{evs[0]['id']}/review", headers=reviewer, json={"decision": "approved"})
    client.post(f"/api/evaluations/{evs[2]['id']}/review", headers=reviewer,
                json={"decision": "rejected", "feedback": "Call recording incomplete."})
    client.post("/api/playground/runs", headers=qm, json={"conversation_id": qa["convs"]["ACME-EMAIL-3002"],
                                                          "config_ids": [qa["strict"], qa["lenient"]]})
    return evs


def test_dashboard_kpis(client, qm, seeded):
    d = client.get("/api/dashboard", headers=qm).json()
    assert d["scope"] == "organization"
    assert d["total_conversations"] == 6
    assert d["evaluated_conversations"] == 3            # playground runs are not production
    assert d["pending_reviews"] == 1
    assert d["human_reviewed_evaluations"] == 2
    assert d["potential_policy_violations"] == 1        # the 50% discount chat
    usable = [e for e in seeded if e["id"] != seeded[2]["id"]]   # rejected one excluded from quality
    assert d["average_quality_score"] == round(sum(e["overall_score"] for e in usable) / 2, 2)
    assert d["ai_accuracy"]["pass_fail_agreement"] == 1.0
    # spend includes ALL runs (production + playground), split by purpose
    assert set(d["cost_by_purpose"]) == {"production", "playground"}
    assert d["estimated_cost_usd"] > 0 and d["tokens"]["input"] > 0
    assert d["average_evaluation_latency_ms"] > 0


def test_reports(client, qm, seeded):
    trends = client.get("/api/analytics/quality-trends?criterion=identity_verification", headers=qm).json()
    assert sum(t["evaluations"] for t in trends) == 2 and "criterion_average" in trends[0]
    topics = {t["topic"] for t in client.get("/api/analytics/recurring-complaints", headers=qm).json()}
    assert "Late delivery" in topics
    ci = client.get("/api/analytics/compliance-issues", headers=qm).json()
    assert ci["claim_verdicts"]["policy_violation"] >= 1
    assert ci["most_breached_policies"]
    assert client.get("/api/analytics/review-disagreement", headers=qm).json()["rejected"] == 1
    costs = client.get("/api/analytics/costs", headers=qm).json()
    assert {m["model"] for m in costs["by_model"]} == {"mock-strict", "mock-lenient"}
    perf = {p["config"]: p for p in client.get("/api/analytics/model-performance", headers=qm).json()}
    assert perf["Strict"]["production_evaluations"] == 2 and perf["Strict"]["status"] == "candidate"


def test_filters(client, qm, seeded):
    assert client.get("/api/dashboard?channel=phone", headers=qm).json()["evaluated_conversations"] == 1
    assert client.get("/api/dashboard?date_from=2030-01-01T00:00:00Z", headers=qm).json()[
        "evaluated_conversations"] == 0
    ci = client.get("/api/analytics/compliance-issues?criterion=policy_compliance", headers=qm).json()
    assert {c["criterion"] for c in ci["failed_criteria"]} <= {"policy_compliance"}


def test_reviewer_sees_quality_but_not_costs(client, data, auth, seeded):
    reviewer = auth(data["users"][("a", Role.REVIEWER)])
    d = client.get("/api/dashboard", headers=reviewer).json()
    assert d["average_quality_score"] is not None and d["estimated_cost_usd"] is None and d["tokens"] is None
    assert client.get("/api/analytics/costs", headers=reviewer).status_code == 403
    assert all(p["avg_cost_usd"] is None for p in client.get("/api/analytics/model-performance",
                                                            headers=reviewer).json())


def test_support_agent_gets_personal_view_only(client, data, auth, seeded):
    agent = auth(data["users"][("a", Role.SUPPORT_AGENT)])
    d = client.get("/api/dashboard", headers=agent).json()
    assert d["scope"] == "personal" and "estimated_cost_usd" not in d
    assert client.get("/api/analytics/quality-trends", headers=agent).status_code == 403


def test_platform_overview_is_super_admin_only(client, data, auth, qm, seeded):
    assert client.get("/api/dashboard/platform", headers=qm).status_code == 403
    rows = {r["organization"]: r for r in client.get("/api/dashboard/platform",
                                                     headers=auth(data["users"]["super"])).json()}
    assert rows["Acme Retail"]["evaluated_conversations"] == 3 and rows["Globex Telecom"]["evaluated_conversations"] == 0


def test_other_org_sees_nothing(client, data, auth, seeded):
    qm_b = auth(data["users"][("b", Role.QUALITY_MANAGER)])
    d = client.get("/api/dashboard", headers=qm_b).json()
    assert d["evaluated_conversations"] == 0 and d["estimated_cost_usd"] == 0
    assert client.get("/api/analytics/quality-trends", headers=qm_b).json() == []
