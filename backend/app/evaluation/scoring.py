"""Stage 'score': deterministic application logic. The model judges; this code decides.

normalised = (score - 1) / 4 * 100        1 -> 0, 3 -> 50, 5 -> 100
overall    = sum(weight * normalised) / sum(weight)      over applicable criteria only
criterion passes  if score >= pass_score
conversation passes if overall >= pass_threshold AND no mandatory criterion failed

Guardrails (each one is logged in `adjustments`):
  G1  a claim marked verified/contradicted must cite evidence. If evidence_ids is empty but the
      explanation itself names valid ids (e.g. "C1 says 5-7 days"), those ids are attached and the
      verdict kept. Only when no evidence is named anywhere does it become insufficient_evidence.
  G2  any policy_violation claim -> mandatory content criteria capped at 2
  G3  prompt injection detected (by our detector or the model) -> needs human review
"""
import re
from dataclasses import dataclass, field

from app.evaluation.output_schema import EvaluationOutput

EVIDENCE_REQUIRED = {"verified", "contradicted"}
_EVIDENCE_REF = re.compile(r"\bC(\d+)\b")
VIOLATION_CAP = 2


def normalise(score: int) -> float:
    return round((score - 1) / 4 * 100, 2)


@dataclass
class ScoreResult:
    overall: float
    passed: bool
    mandatory_failed: list[str]
    criterion_results: list[dict]
    claims: list[dict]
    adjustments: list[dict] = field(default_factory=list)
    needs_review: bool = False
    policy_violation_count: int = 0


def score(output: EvaluationOutput, *, criteria: list[dict], pass_threshold: float,
          detector_flags: list[dict], evidence_ids: set[str] | None = None) -> ScoreResult:
    adjustments: list[dict] = []

    # G1: verdicts that claim evidence must cite evidence
    claims = []
    for c in output.claims:
        d = c.model_dump()
        if d["verdict"] in EVIDENCE_REQUIRED and not d["evidence_ids"]:
            named = [f"C{n}" for n in dict.fromkeys(_EVIDENCE_REF.findall(d["explanation"]))]
            named = [i for i in named if evidence_ids is None or i in evidence_ids]
            if named:
                adjustments.append({"rule": "G1", "message_id": d["message_id"], "verdict": d["verdict"],
                                    "attached_evidence": named,
                                    "reason": "Evidence was named in the explanation but missing from "
                                              "evidence_ids; attached it and kept the verdict."})
                d["evidence_ids"] = named
            else:
                adjustments.append({"rule": "G1", "message_id": d["message_id"], "from": d["verdict"],
                                    "to": "insufficient_evidence",
                                    "reason": f"'{d['verdict']}' requires cited evidence; none was cited."})
                d["verdict"] = "insufficient_evidence"
        claims.append(d)
    violations = sum(1 for c in claims if c["verdict"] == "policy_violation")

    judged = {j.key: j for j in output.criteria}
    results, total_w, weighted = [], 0.0, 0.0
    for c in criteria:
        j = judged[c["key"]]
        s = j.score
        # G2: a found violation cannot coexist with a high compliance-type score
        if violations and c["type"] == "content" and c.get("mandatory") and s > VIOLATION_CAP:
            adjustments.append({"rule": "G2", "criterion": c["key"], "from": s, "to": VIOLATION_CAP,
                                "reason": f"{violations} policy violation(s) found; mandatory content criteria "
                                          f"are capped at {VIOLATION_CAP}."})
            s = VIOLATION_CAP
        norm = normalise(s)
        passed = s >= c["pass_score"]
        results.append({
            "key": c["key"], "name": c["name"], "type": c["type"], "weight": c["weight"],
            "mandatory": bool(c.get("mandatory")), "pass_score": c["pass_score"], "source": c.get("source"),
            "score": s, "model_score": j.score, "normalised": norm, "passed": passed,
            "explanation": j.explanation, "message_ids": j.message_ids, "evidence_ids": j.evidence_ids,
        })
        total_w += c["weight"]
        weighted += c["weight"] * norm

    overall = round(weighted / total_w, 2) if total_w else 0.0
    mandatory_failed = [r["key"] for r in results if r["mandatory"] and not r["passed"]]

    # G3: injection attempts always go to a human
    needs_review = bool(detector_flags) or output.injection_detected
    if needs_review:
        adjustments.append({"rule": "G3", "reason": "Possible prompt injection in the transcript; "
                                                    "flagged for human review.",
                            "detector": detector_flags, "model_reported": output.injection_detected})

    return ScoreResult(overall=overall, passed=overall >= pass_threshold and not mandatory_failed,
                       mandatory_failed=mandatory_failed, criterion_results=results, claims=claims,
                       adjustments=adjustments, needs_review=needs_review, policy_violation_count=violations)


def rescore(criterion_results: list[dict], overrides: dict[str, int], pass_threshold: float) -> dict:
    """Recalculate a result with human scores, using exactly the same rules as for the AI."""
    results, total_w, weighted = [], 0.0, 0.0
    for r in criterion_results:
        s = overrides.get(r["key"], r["score"])
        norm = normalise(s)
        results.append({**r, "score": s, "normalised": norm, "passed": s >= r["pass_score"],
                        "overridden": r["key"] in overrides})
        total_w += r["weight"]
        weighted += r["weight"] * norm
    overall = round(weighted / total_w, 2) if total_w else 0.0
    mandatory_failed = [r["key"] for r in results if r["mandatory"] and not r["passed"]]
    return {"overall": overall, "passed": overall >= pass_threshold and not mandatory_failed,
            "mandatory_failed": mandatory_failed, "criterion_results": results}
