"""Stage 'render': fill the prompt template's blanks.

Security: transcript text is escaped so a customer cannot close the <transcript> tag or forge
message/evidence labels like "[M5] Agent:" or "[C2]" inside their own message.
"""
import re

from app.models import Message

_TAG = re.compile(r"<\s*/?\s*(transcript|system|instructions?)\s*>", re.I)
_LABEL = re.compile(r"\[\s*([MC])\s*(\d+)\s*\]")


def sanitize(text: str) -> str:
    text = _TAG.sub("[tag removed]", text)
    return _LABEL.sub(r"(\1\2)", text)


def render_criteria(criteria: list[dict], pass_threshold: float) -> str:
    lines = [f"Overall pass mark (computed by the system, not by you): {pass_threshold:g}/100", ""]
    for i, c in enumerate(criteria, 1):
        flags = [c["type"], f"weight {c['weight']:g}", f"passes at {c['pass_score']}/5"]
        if c.get("mandatory"):
            flags.append("MANDATORY")
        lines.append(f"{i}. key={c['key']} | {c['name']} ({', '.join(flags)})")
        lines.append(f"   What good looks like: {c['description']}")
        if c.get("rule"):
            lines.append(f"   Rule: {c['rule']}")
        if c.get("source"):
            lines.append(f"   Rule source: {c['source']}")
    return "\n".join(lines)


def render_evidence(evidence: list[dict]) -> str:
    if not evidence:
        return ("(No relevant company documents were found for this conversation. Claims that depend on policy "
                "must be marked insufficient_evidence.)")
    blocks = []
    for e in evidence:
        header = f"[{e['id']}] {e['title']}" + (f" > {e['section']}" if e.get("section") else "")
        blocks.append(f"{header}\n{e['text']}")
    return "\n\n".join(blocks)


def render_transcript(messages: list[Message]) -> str:
    lines = []
    for m in messages:
        who = m.speaker_role.value.capitalize() + (f" ({sanitize(m.speaker_name)})" if m.speaker_name else "")
        ts = f" [{m.timestamp.isoformat(timespec='minutes')}]" if m.timestamp else ""
        lines.append(f"[M{m.seq}] {who}{ts}: {sanitize(m.text)}")
    return "\n".join(lines)


def fill(template: str, values: dict[str, str]) -> str:
    out = template
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", value)
    return out
