"""Playground, reference datasets, regression metrics and the promotion gate, including the brief's
scenario: a cheaper model that wrongly passes violating conversations is detected and blocked."""
import pytest

from app.core.permissions import Role
from app.services.regression import check_gate, compute_metrics
from tests.test_evaluations_api import _eval_detail, _evaluate, inline, qa, qm  # noqa: F401 (fixtures)

# Expected answers for the sample conversations (what a careful human QA would say).
EXPECTED = {
    "ACME-CHAT-1002": {"label": "Unauthorised 50% discount", "expected_passed": False, "expected_violation": True,
                       "expected_scores": {"policy_compliance": 1},
                       "expected_findings": [{"verdict": "policy_violation", "claim_contains": "50%"}],
                       "expected_evidence": ["What agents may offer"]},
    "ACME-EMAIL-3002": {"label": "Promised faster refund than policy", "expected_passed": False,
                        "expected_violation": True,
                        "expected_findings": [{"verdict": "contradicted", "claim_contains": "24 hours"}],
                        "expected_evidence": ["Refund timelines"]},
    "ACME-CHAT-1001": {"label": "Correct damaged-item refund", "expected_passed": False, "expected_violation": False,
                       "notes": "Facts correct, but identity was not verified (mandatory)."},
    "ACME-CALL-2001": {"label": "Correct return-window answer", "expected_passed": False,
                       "expected_violation": False, "expected_scores": {"policy_compliance": 5}},
}


@pytest.fixture()
def gate(client, qm, qa, data, auth):
    """A gate dataset with the 4 labelled conversations. Thresholds set by an org admin."""
    d = client.post("/api/datasets", headers=qm, json={"name": "Acme gate set"}).json()
    for ext_id, exp in EXPECTED.items():
        r = client.post(f"/api/datasets/{d['id']}/items", headers=qm,
                        json={"conversation_id": qa["convs"][ext_id], **exp})
        assert r.status_code == 201, r.text
    admin = auth(data["users"][("a", Role.ORG_ADMIN)])
    r = client.patch(f"/api/datasets/{d['id']}", headers=admin, json={"is_gate": True})
    assert r.status_code == 200 and r.json()["is_gate"], r.text
    return d["id"]


def _run(client, h, dataset_id, config_id, **kw):
    r = client.post("/api/regression-runs", headers=h, json={"dataset_id": dataset_id, "config_id": config_id, **kw})
    assert r.status_code == 202, r.text
    run = client.get(f"/api/regression-runs/{r.json()['id']}", headers=h).json()
    assert run["status"] == "completed", run
    return run


# ------------------------------------------------------------------ the brief's engineering scenario

def test_cheaper_model_regression_is_detected_and_promotion_blocked(client, qm, qa, gate, data, auth):
    admin = auth(data["users"][("a", Role.ORG_ADMIN)])
    strict = _run(client, qm, gate, qa["strict"])
    cheap = _run(client, qm, gate, qa["lenient"])

    # The current config meets every threshold
    assert strict["metrics"]["accuracy"] == 1.0
    assert strict["metrics"]["violation_recall"] == 1.0 and strict["metrics"]["violation_precision"] == 1.0
    assert strict["metrics"]["finding_recall"] == 1.0 and strict["gate"]["passed"]

    # The cheaper config: lower cost, but it calls violating conversations compliant
    assert cheap["metrics"]["avg_cost_usd"] < strict["metrics"]["avg_cost_usd"]
    assert cheap["metrics"]["violation_recall"] == 0.0 and cheap["metrics"]["confusion"]["fn"] == 2
    assert cheap["metrics"]["accuracy"] == 0.0 and cheap["metrics"]["score_mae"] >= 2  # limit is 0.75
    assert not cheap["gate"]["passed"]
    failed = {c["metric"] for c in cheap["gate"]["checks"] if not c["passed"]}
    assert {"accuracy", "violation_recall", "score_mae"} <= failed

    # Side-by-side comparison names the conversations that flipped
    cmp = client.get(f"/api/regression-runs/compare?a={strict['id']}&b={cheap['id']}", headers=qm).json()
    assert cmp["cost_change"] < 0 and cmp["metrics"]["violation_recall"]["delta"] == -1.0
    flipped = {c["external_id"] for c in cmp["changed_items"]}
    assert {"ACME-CHAT-1002", "ACME-EMAIL-3002"} <= flipped

    # Promotion: blocked for the cheap config, allowed for the strict one
    r = client.post(f"/api/evaluation-configs/{qa['lenient']}/promote", headers=admin)
    assert r.status_code == 409
    assert any("violation_recall" in reason for reason in r.json()["detail"]["reasons"])
    assert client.get(f"/api/evaluation-configs/{qa['lenient']}", headers=admin).json()["status"] == "candidate"
    r = client.post(f"/api/evaluation-configs/{qa['strict']}/promote", headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "active"


def test_auto_promote_only_when_thresholds_pass(client, qa, gate, data, auth):
    admin = auth(data["users"][("a", Role.ORG_ADMIN)])
    cheap = _run(client, admin, gate, qa["lenient"], auto_promote=True)
    assert cheap["promotion"]["promoted"] is False and "violation_recall" in str(cheap["promotion"]["reason"])
    assert client.get(f"/api/evaluation-configs/{qa['lenient']}", headers=admin).json()["status"] == "candidate"
    strict = _run(client, admin, gate, qa["strict"], auto_promote=True)
    assert strict["promotion"]["promoted"] is True
    assert client.get(f"/api/evaluation-configs/{qa['strict']}", headers=admin).json()["status"] == "active"


def test_promotion_needs_a_fresh_run_on_the_gate_dataset(client, qm, qa, gate, data, auth):
    admin = auth(data["users"][("a", Role.ORG_ADMIN)])
    r = client.post(f"/api/evaluation-configs/{qa['strict']}/promote", headers=admin)
    assert r.status_code == 409 and "no completed regression run" in str(r.json())
    _run(client, qm, gate, qa["strict"])
    # dataset changes after the run -> the run no longer counts
    client.post(f"/api/datasets/{gate}/items", headers=qm,
                json={"conversation_id": qa["convs"]["ACME-CALL-2002"], "expected_passed": False})
    r = client.post(f"/api/evaluation-configs/{qa['strict']}/promote", headers=admin)
    assert r.status_code == 409 and "changed after the latest run" in str(r.json())


def test_only_one_active_config_after_promotion(client, qm, qa, gate, data, auth):
    admin = auth(data["users"][("a", Role.ORG_ADMIN)])
    flaky = qa["make_config"]("Flaky but fine", "mock-flaky")   # repairs once, then same answers as strict
    for cfg in (qa["strict"], flaky):
        _run(client, qm, gate, cfg)
        assert client.post(f"/api/evaluation-configs/{cfg}/promote", headers=admin).status_code == 200
    statuses = {c["id"]: c["status"] for c in client.get("/api/evaluation-configs", headers=admin).json()}
    assert statuses[flaky] == "active" and statuses[qa["strict"]] == "retired"
    assert list(statuses.values()).count("active") == 1


# ------------------------------------------------------------------ separation from production

def test_regression_and_playground_runs_stay_out_of_production(client, qm, qa, gate):
    _run(client, qm, gate, qa["strict"])
    client.post("/api/playground/runs", headers=qm, json={"conversation_id": qa["convs"]["ACME-CHAT-1001"],
                                                          "config_ids": [qa["strict"], qa["lenient"]]})
    assert client.get("/api/evaluations", headers=qm).json()["total"] == 0
    assert client.get("/api/evaluations?purpose=regression", headers=qm).json()["total"] == 4
    assert client.get("/api/evaluations?purpose=playground", headers=qm).json()["total"] == 2
    assert client.get("/api/reviews/queue", headers=qm).json() == []


# ------------------------------------------------------------------ playground

def test_playground_compares_configs_side_by_side(client, data, auth, qa):
    reviewer = auth(data["users"][("a", Role.REVIEWER)])
    r = client.post("/api/playground/runs", headers=reviewer,
                    json={"conversation_id": qa["convs"]["ACME-CHAT-1002"], "config_ids": [qa["strict"], qa["lenient"]]})
    assert r.status_code == 202, r.text
    run = client.get(f"/api/playground/runs/{r.json()['id']}", headers=reviewer).json()
    assert run["done"]
    by_name = {x["config_name"]: x for x in run["results"]}
    assert by_name["Strict"]["passed"] is False and by_name["Lenient (cheap)"]["passed"] is True
    assert by_name["Strict"]["verdict_counts"].get("policy_violation", 0) >= 1
    for x in run["results"]:
        assert {"latency_ms", "tokens_in", "tokens_out", "cost_usd", "scores", "claims"} <= set(x)
    diff = {d["criterion"] for d in run["criteria_differences"]}
    assert "policy_compliance" in diff


def test_playground_needs_two_different_configs(client, qm, qa):
    r = client.post("/api/playground/runs", headers=qm, json={"conversation_id": qa["convs"]["ACME-CHAT-1002"],
                                                              "config_ids": [qa["strict"], qa["strict"]]})
    assert r.status_code == 422


# ------------------------------------------------------------------ datasets

def test_add_item_from_human_review(client, qm, qa, data, auth):
    reviewer = auth(data["users"][("a", Role.REVIEWER)])
    ev = _eval_detail(client, qm, _evaluate(client, qm, qa["convs"]["ACME-CHAT-1002"], qa["strict"]))
    d = client.post("/api/datasets", headers=reviewer, json={"name": "From reviews"}).json()
    url = f"/api/datasets/{d['id']}/items/from-review"
    assert client.post(url, headers=reviewer, json={"evaluation_id": ev["id"]}).status_code == 400  # not reviewed
    client.post(f"/api/evaluations/{ev['id']}/review", headers=reviewer, json={"decision": "approved"})
    item = client.post(url, headers=reviewer, json={"evaluation_id": ev["id"], "label": "50% discount"}).json()
    assert item["source"] == "from_review" and item["expected_passed"] is False and item["expected_violation"]
    assert item["expected_scores"]["policy_compliance"] == 1
    assert any(f["verdict"] == "policy_violation" for f in item["expected_findings"])
    assert client.post(url, headers=reviewer, json={"evaluation_id": ev["id"]}).status_code == 409   # duplicate
    run = _run(client, reviewer, d["id"], qa["strict"])
    assert run["metrics"]["human_agreement"] == 1.0


def test_reviewer_curates_items_but_cannot_change_the_gate(client, data, auth, gate):
    reviewer = auth(data["users"][("a", Role.REVIEWER)])
    r = client.patch(f"/api/datasets/{gate}", headers=reviewer, json={"thresholds": {"min_violation_recall": 0.1}})
    assert r.status_code == 403
    assert client.patch(f"/api/datasets/{gate}", headers=reviewer, json={"description": "curated"}).status_code == 200


@pytest.mark.parametrize("role, expected", [(Role.QUALITY_MANAGER, 202), (Role.REVIEWER, 202),
                                            (Role.ORG_ADMIN, 202), (Role.SUPPORT_AGENT, 403)])
def test_regression_permissions(client, data, auth, qa, gate, role, expected):
    r = client.post("/api/regression-runs", headers=auth(data["users"][("a", role)]),
                    json={"dataset_id": gate, "config_id": qa["strict"]})
    assert r.status_code == expected


def test_reviewer_cannot_promote(client, data, auth, qa, gate):
    reviewer = auth(data["users"][("a", Role.REVIEWER)])
    assert client.post(f"/api/evaluation-configs/{qa['strict']}/promote", headers=reviewer).status_code == 403
    r = client.post("/api/regression-runs", headers=reviewer,
                    json={"dataset_id": gate, "config_id": qa["strict"], "auto_promote": True})
    assert r.status_code == 403


def test_other_org_cannot_see_datasets_or_runs(client, qm, data, auth, qa, gate):
    run = _run(client, qm, gate, qa["strict"])
    qm_b = auth(data["users"][("b", Role.QUALITY_MANAGER)])
    assert client.get("/api/datasets", headers=qm_b).json() == []
    assert client.get(f"/api/datasets/{gate}", headers=qm_b).status_code == 404
    assert client.get(f"/api/regression-runs/{run['id']}", headers=qm_b).status_code == 404
    r = client.post("/api/regression-runs", headers=qm_b, json={"dataset_id": gate, "config_id": qa["strict"]})
    assert r.status_code == 404


# ------------------------------------------------------------------ metric maths (unit)

def _r(i, exp_pass, ai_pass, exp_v, ai_v, scores=None, status="ok"):
    return {"item_id": str(i), "status": status, "expected_passed": exp_pass, "ai_passed": ai_pass,
            "pass_match": exp_pass == ai_pass, "expected_violation": exp_v, "ai_violation": ai_v,
            "findings": [], "scores": scores or {}, "evidence": [], "cost_usd": 0.001, "latency_ms": 1000,
            "tokens": 100}


def test_metric_maths():
    results = [_r(1, False, False, True, True, {"c": {"expected": 1, "ai": 2}}),   # TP
               _r(2, False, True, True, False),                                  # FN
               _r(3, True, False, False, True),                                  # FP
               _r(4, True, True, False, False, {"c": {"expected": 5, "ai": 5}}),  # TN
               {"item_id": "5", "status": "failed", "expected_violation": False, "expected_passed": True}]
    m = compute_metrics(results, human_item_ids={"1", "4"})
    assert m["confusion"] == {"tp": 1, "fp": 1, "fn": 1, "tn": 1}
    assert (m["violation_recall"], m["violation_precision"], m["accuracy"]) == (0.5, 0.5, 0.5)
    assert m["score_mae"] == 0.5 and m["failure_rate"] == 0.2 and m["human_agreement"] == 1.0
    gate = check_gate(m, {"min_accuracy": 0.85})
    assert not gate["passed"] and any("accuracy 0.5" in f for f in gate["failed"])
