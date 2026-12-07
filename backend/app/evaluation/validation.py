"""Stage 'validate': never trust model output.

Checks: valid JSON, matches the schema, every applicable criterion scored exactly once, no unknown
criteria, every cited message id (M#) and evidence id (C#) really was in the input.
Returns a list of plain-language problems; the engine sends them back to the model once ("repair").
"""
import json

from pydantic import ValidationError

from app.evaluation.output_schema import EvaluationOutput


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    return t.strip()


def validate_output(text: str, *, criterion_keys: list[str], message_ids: set[str],
                    evidence_ids: set[str]) -> tuple[EvaluationOutput | None, list[str]]:
    try:
        data = json.loads(_strip_fences(text))
    except json.JSONDecodeError as e:
        return None, [f"Response is not valid JSON ({e.msg} at position {e.pos})."]
    try:
        out = EvaluationOutput.model_validate(data)
    except ValidationError as e:
        return None, [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:10]]

    problems: list[str] = []
    seen = [c.key for c in out.criteria]
    missing = [k for k in criterion_keys if k not in seen]
    unknown = [k for k in seen if k not in criterion_keys]
    dupes = sorted({k for k in seen if seen.count(k) > 1})
    if missing:
        problems.append(f"Missing scores for criteria: {', '.join(missing)}.")
    if unknown:
        problems.append(f"Unknown criteria keys (do not invent criteria): {', '.join(unknown)}.")
    if dupes:
        problems.append(f"Criteria scored more than once: {', '.join(dupes)}.")

    def check_ids(where: str, ids: list[str], valid: set[str], kind: str):
        bad = [i for i in ids if i not in valid]
        if bad:
            problems.append(f"{where} cites {kind} that do not exist: {', '.join(bad)}.")

    for c in out.criteria:
        check_ids(f"criterion '{c.key}'", c.message_ids, message_ids, "messages")
        check_ids(f"criterion '{c.key}'", c.evidence_ids, evidence_ids, "evidence")
    for i, cl in enumerate(out.claims):
        check_ids(f"claim {i + 1}", [cl.message_id], message_ids, "messages")
        check_ids(f"claim {i + 1}", cl.evidence_ids, evidence_ids, "evidence")
    check_ids("injection report", out.injection_message_ids, message_ids, "messages")
    return (out if not problems else None), problems


def repair_instructions(problems: list[str]) -> str:
    bullet = "\n".join(f"- {p}" for p in problems)
    return ("\n\n## Your previous answer was rejected\nFix these problems and return the complete corrected JSON. "
            f"Only use message ids and evidence ids that appear above.\n{bullet}")
