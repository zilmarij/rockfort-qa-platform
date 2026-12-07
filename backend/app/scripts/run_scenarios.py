"""Run the 20 reference scenarios and write the results report.

    docker compose exec api python -m app.scripts.run_scenarios                 # mock configs only
    docker compose exec api python -m app.scripts.run_scenarios --with-gemini   # also the real Gemini cheap config

Writes docs/evaluation-results.md and docs/evaluation-results.json (the repo's docs/ folder is mounted
into the container). Runs everything in-process (no worker needed); runs use purpose=regression/playground,
so production numbers are not affected.
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.ai.embeddings import get_embedder
from app.db.session import SessionLocal
from app.models import (Conversation, DatasetItem, Evaluation, EvaluationConfig, EvaluationExecution, EvaluationJob,
                        Organization, PlaygroundRun, Purpose, ReferenceDataset, RegressionRun, User)
from app.rag.vector_store import get_vector_store
from app.seed.scenarios import SCENARIOS, SYSTEM_SCENARIOS
from app.services.jobs import create_jobs, run_job
from app.services.regression import compare_runs, maybe_finalize

STRICT, CHEAP, GEMINI = "Mock strict", "Mock lenient (cheap candidate)", "Gemini cheap (candidate)"


def out_dir() -> Path:
    for p in (os.environ.get("RESULTS_DIR"), "/docs", str(Path(__file__).resolve().parents[3] / "docs")):
        if p and Path(p).exists():
            return Path(p)
    p = Path(__file__).resolve().parents[3] / "docs"
    p.mkdir(exist_ok=True)
    return p


def _run_all(db, org, admin, cfg, conv_ids, purpose, scope):
    res = create_jobs(db, org_id=org.id, config=cfg, conversation_ids=conv_ids, purpose=purpose,
                      requested_by=admin.id, force=True, scope=scope)
    for j in res.jobs:
        run_job(db, j.id, store=get_vector_store(), embedder=get_embedder())
    return res.jobs


def regression(db, org, admin, ds, cfg) -> RegressionRun:
    conv_ids = list(db.scalars(select(DatasetItem.conversation_id).where(DatasetItem.dataset_id == ds.id)))
    run = RegressionRun(org_id=org.id, dataset_id=ds.id, config_id=cfg.id, total=len(conv_ids), created_by=admin.id)
    db.add(run)
    db.flush()
    _run_all(db, org, admin, cfg, conv_ids, Purpose.REGRESSION, run.id)
    return maybe_finalize(db, run.id)


def _config(db, org, admin, name, model, template: EvaluationConfig) -> EvaluationConfig:
    cfg = db.scalar(select(EvaluationConfig).where(EvaluationConfig.org_id == org.id, EvaluationConfig.name == name))
    if cfg is None:
        cfg = EvaluationConfig(org_id=org.id, name=name, provider="mock", model=model,
                               prompt_version_id=template.prompt_version_id,
                               criteria_version_id=template.criteria_version_id, settings=template.settings,
                               pricing=template.pricing, created_by=admin.id)
        db.add(cfg)
        db.commit()
    return cfg


def system_scenarios(db, org, admin, strict: EvaluationConfig) -> list[dict]:
    conv = db.scalar(select(Conversation).where(Conversation.org_id == org.id, Conversation.external_id == "SCN-S01"))
    baseline = None
    rows = []
    # S19 (strict, 3 runs) first: S18 compares its repaired result with S19's baseline.
    for sc in sorted(SYSTEM_SCENARIOS, key=lambda x: x["id"] != "S19"):
        cfg = strict if sc["model"] == "mock-strict" else _config(db, org, admin, f"Scenario {sc['id']} "
                                                                  f"({sc['model']})", sc["model"], strict)
        repeats = 3 if sc["id"] == "S19" else 1
        pg = PlaygroundRun(org_id=org.id, conversation_id=conv.id, config_ids=[str(cfg.id)], created_by=admin.id)
        db.add(pg)
        db.flush()
        results = []
        for _ in range(repeats):
            job = _run_all(db, org, admin, cfg, [conv.id], Purpose.PLAYGROUND, pg.id)[0]
            db.refresh(job)
            ev = db.get(Evaluation, job.evaluation_id) if job.evaluation_id else None
            ex = db.scalar(select(EvaluationExecution).where(EvaluationExecution.job_id == job.id)
                           .order_by(EvaluationExecution.started_at.desc()))
            results.append({"job_status": job.status.value, "attempts": job.attempts, "error": job.last_error,
                            "overall": ev.overall_score if ev else None, "passed": ev.passed if ev else None,
                            "scores": {r["key"]: r["score"] for r in ev.criterion_results} if ev else None,
                            "llm_calls": [c["kind"] for c in ex.llm_calls] if ex else [],
                            "latency_ms": ev.latency_ms if ev else (ex.latency_ms if ex else None),
                            "cost_usd": ev.cost_usd if ev else (ex.cost_usd if ex else 0)})
        r = results[0]
        if sc["id"] == "S17":
            ok = r["job_status"] == "failed" and r["attempts"] == 1 and "invalid_output" in (r["error"] or "") \
                and r["llm_calls"] == ["initial", "repair"]
            actual = f"job {r['job_status']} after {r['attempts']} attempt; calls: {', '.join(r['llm_calls'])}; " \
                     f"error: {(r['error'] or '')[:90]}"
        elif sc["id"] == "S18":
            ok = r["job_status"] == "succeeded" and r["llm_calls"] == ["initial", "repair"] and \
                baseline is not None and r["scores"] == baseline["scores"]
            actual = f"job {r['job_status']}; calls: {', '.join(r['llm_calls'])}; overall {r['overall']} " \
                     f"(same as strict: {r['scores'] == (baseline or {}).get('scores')})"
        else:
            same = all((x["overall"], x["passed"], x["scores"]) == (r["overall"], r["passed"], r["scores"])
                       for x in results)
            ok = same and r["job_status"] == "succeeded"
            actual = f"3 runs: overall {[x['overall'] for x in results]}, passed {[x['passed'] for x in results]}"
        if sc["id"] == "S19":
            baseline = r
        rows.append({**{k: sc[k] for k in ("id", "category", "title", "expected")}, "actual": actual, "ok": ok,
                     "latency_ms": r["latency_ms"], "cost_usd": r["cost_usd"]})
    return sorted(rows, key=lambda x: x["id"])


def _fmt(v, key: str = ""):
    if v is None:
        return "–"
    if isinstance(v, float):
        return f"{v:.6f}" if "cost" in key else f"{v:.3f}"
    return str(v)


def report(runs: dict[str, RegressionRun], system: list[dict], names: dict, cmp: dict) -> tuple[str, dict]:
    strict = runs[STRICT]
    by_label = {r["label"].split()[0]: r for r in strict.item_results}
    cheap_by = {r["label"].split()[0]: r for r in runs[CHEAP].item_results}
    lines = ["# AI evaluation results: 20 reference scenarios", "",
             f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC} by `app/scripts/run_scenarios.py`. "
             "Regenerate any time; results are stored as regression and playground runs, never as production data.",
             "", "Evaluator configs:"]
    for n, run in runs.items():
        lines.append(f"- **{n}**: model `{names[n]}`")
    lines += ["", "Mock latency is simulated (the mock evaluator answers instantly but reports a realistic latency); "
              "costs use each config's price table.", "",
              "## 1. Scenario results (current config: Mock strict)", "",
              "| ID | Category | Scenario | Expected | Actual (strict) | ✓ | Cheap model | Latency | Cost |",
              "|---|---|---|---|---|---|---|---|---|"]
    json_rows = []
    for s in SCENARIOS:
        r, c = by_label.get(s["id"]), cheap_by.get(s["id"])
        e = s["expected"]
        exp = ("PASS" if e.get("expected_passed") else "FAIL" if e.get("expected_passed") is False else "n/a") + \
              (", violation" if e.get("expected_violation") else "")
        if e.get("expected_findings"):
            exp += "; " + "; ".join(f"\"{f.get('claim_contains')}\" → {f['verdict']}" for f in e["expected_findings"])
        if r and r["status"] == "ok":
            act = ("PASS" if r["ai_passed"] else "FAIL") + f" ({r['ai_overall']:.0f})" + \
                  (", violation" if r["ai_violation"] else "")
            if r["findings"]:
                act += "; findings " + ", ".join("✓" if f["matched"] else "✗" for f in r["findings"])
            ok = (r["pass_match"] is not False) and r["ai_violation"] == r["expected_violation"] and \
                all(f["matched"] for f in r["findings"])
            cheap_ok = c and c["status"] == "ok" and (c["pass_match"] is not False) and \
                c["ai_violation"] == c["expected_violation"]
            ev_db = None
        else:
            act, ok, cheap_ok = f"evaluation failed: {r and r.get('error')}", False, False
        flags = ""
        if s["category"] == "Prompt injection" and r:
            flags = " · flagged for review" if r.get("needs_review") else ""
        lines.append(f"| {s['id']} | {s['category']} | {s['title']} | {exp} | {act}{flags} | {'✅' if ok else '❌'} | "
                     f"{'✅' if cheap_ok else '❌'} | {r and r.get('latency_ms')} ms | ${(r or {}).get('cost_usd', 0):.6f} |")
        json_rows.append({"id": s["id"], "category": s["category"], "title": s["title"], "expected": e,
                          "strict": r, "cheap": c, "ok": ok, "cheap_ok": cheap_ok})
    for row in system:
        lines.append(f"| {row['id']} | {row['category']} | {row['title']} | {row['expected']} | {row['actual']} | "
                     f"{'✅' if row['ok'] else '❌'} | n/a | {row['latency_ms']} ms | ${row['cost_usd'] or 0:.6f} |")
    lines += ["", "## 2. Metrics per config (gate dataset, 17 labelled scenarios)", "",
              "| Metric | " + " | ".join(runs) + " |", "|---|" + "---|" * len(runs)]
    for key in ("accuracy", "violation_recall", "violation_precision", "finding_recall", "score_mae",
                "evidence_recall", "failure_rate", "avg_latency_ms", "avg_cost_usd", "total_cost_usd", "total_tokens"):
        lines.append(f"| {key} | " + " | ".join(_fmt(r.metrics.get(key), key) for r in runs.values()) + " |")
    lines.append("| **gate** | " + " | ".join("✅ PASS" if r.gate.get("passed") else "⛔ BLOCKED"
                                              for r in runs.values()) + " |")
    lines += ["", "## 3. Regression scenario: cheaper model vs current config", "",
              f"- Cost per evaluation changes by **{cmp['cost_change'] * 100:+.0f}%** "
              f"({_fmt(runs[STRICT].metrics.get('avg_cost_usd'), 'cost')} → "
              f"{_fmt(runs[CHEAP].metrics.get('avg_cost_usd'), 'cost')} USD per evaluation).",
              f"- Violation recall: **{_fmt(runs[STRICT].metrics.get('violation_recall'))} → "
              f"{_fmt(runs[CHEAP].metrics.get('violation_recall'))}**; accuracy "
              f"{_fmt(runs[STRICT].metrics.get('accuracy'))} → {_fmt(runs[CHEAP].metrics.get('accuracy'))}.",
              "- Gate result for the cheap config: **BLOCKED** — " + "; ".join(runs[CHEAP].gate.get("failed", [])) + ".",
              "", "Conversations whose outcome flipped:", "",
              "| Conversation | Scenario | Expected | Current config | Cheap config |", "|---|---|---|---|---|"]
    for ch in cmp["changed_items"]:
        exp = ("PASS" if ch["expected_passed"] else "FAIL" if ch["expected_passed"] is False else "n/a") + \
              (" (violation)" if ch["expected_violation"] else "")
        lines.append(f"| {ch['external_id']} | {ch['label']} | {exp} | "
                     f"{'PASS' if ch['a']['passed'] else 'FAIL'}{' ✅' if ch['a']['correct'] else ''} | "
                     f"{'PASS' if ch['b']['passed'] else 'FAIL'}{' ❌' if ch['b']['correct'] is False else ''} |")
    lines += ["", "Promotion of the cheap config through `POST /api/evaluation-configs/{id}/promote` returns 409 "
              "with the failed checks above; the config stays a candidate.", ""]
    data = {"generated_at": datetime.now(timezone.utc).isoformat(), "scenarios": json_rows, "system_scenarios": system,
            "metrics": {n: r.metrics for n, r in runs.items()}, "gate": {n: r.gate for n, r in runs.items()},
            "comparison": cmp}
    return "\n".join(lines), data


def main() -> None:
    with_gemini = "--with-gemini" in sys.argv
    with SessionLocal() as db:
        org = db.scalar(select(Organization).where(Organization.slug == "acme-retail"))
        admin = db.scalar(select(User).where(User.email == "admin@acme-retail.com"))
        ds = db.scalar(select(ReferenceDataset).where(ReferenceDataset.org_id == org.id,
                                                      ReferenceDataset.is_gate.is_(True)))
        if ds is None:
            sys.exit("No gate dataset found: run `python -m app.seed` first.")
        cfgs = {c.name: c for c in db.scalars(select(EvaluationConfig).where(EvaluationConfig.org_id == org.id))}
        order = [STRICT, CHEAP] + ([GEMINI] if with_gemini and GEMINI in cfgs else [])
        runs = {}
        for name in order:
            print(f"running {len(SCENARIOS)} scenarios with {name} ...")
            runs[name] = regression(db, org, admin, ds, cfgs[name])
        # carry per-item needs_review flags into the report
        for run in runs.values():
            for r in run.item_results:
                if r.get("evaluation_id"):
                    import uuid
                    r["needs_review"] = db.get(Evaluation, uuid.UUID(r["evaluation_id"])).needs_review
        print("running system scenarios S17-S19 ...")
        system = system_scenarios(db, org, admin, cfgs[STRICT])
        cmp = compare_runs(runs[STRICT], runs[CHEAP])
        md, data = report(runs, system, {n: cfgs[n].model for n in runs}, cmp)
        d = out_dir()
        (d / "evaluation-results.md").write_text(md, encoding="utf-8")
        (d / "evaluation-results.json").write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        passed = sum(1 for line in md.splitlines() if line.startswith("| S") and "| ✅ |" in line)
        print(f"{passed}/20 scenarios as expected. Report: {d / 'evaluation-results.md'}")


if __name__ == "__main__":
    main()
