"""Format parsers: text -> list of raw conversation dicts.

They only understand *layout*. They raise FileFormatError when the file as a
whole cannot be read; per-conversation problems (bad speaker, missing text)
are left to NormalizedConversation so they are reported per item.
"""
import csv
import io
import json
import re

from app.services.ingestion.normalized import SPEAKER_ALIASES


class FileFormatError(ValueError):
    pass


def _first(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


# ---------------------------------------------------------------- JSON

def _json_message(m) -> dict:
    if not isinstance(m, dict):
        return {"speaker_role": None, "text": str(m)}
    return {
        "speaker_role": _first(m, "speaker_role", "speaker", "role", "from"),
        "speaker_name": _first(m, "speaker_name", "name"),
        "timestamp": _first(m, "timestamp", "time", "ts", "sent_at"),
        "text": _first(m, "text", "message", "content", "body", default=""),
    }


def _json_conversation(c) -> dict:
    if not isinstance(c, dict):
        raise FileFormatError("each conversation must be a JSON object")
    agent = c.get("agent")
    agent_email = _first(c, "agent_email") or (agent.get("email") if isinstance(agent, dict) else agent)
    known = {"external_id", "id", "conversation_id", "channel", "subject", "customer_name", "customer",
             "agent_email", "agent", "started_at", "ended_at", "messages", "transcript", "metadata"}
    return {
        "external_id": _first(c, "external_id", "conversation_id", "id"),
        "channel": c.get("channel"),
        "subject": c.get("subject"),
        "customer_name": _first(c, "customer_name", "customer"),
        "agent_email": agent_email,
        "started_at": c.get("started_at"),
        "ended_at": c.get("ended_at"),
        # Unknown top-level fields are kept, not dropped.
        "metadata": {**(c.get("metadata") or {}), **{k: v for k, v in c.items() if k not in known}},
        "messages": [_json_message(m) for m in (_first(c, "messages", "transcript", default=[]) or [])],
    }


def parse_json(text: str) -> list[dict]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise FileFormatError(f"invalid JSON: {e.msg} (line {e.lineno})") from e
    if isinstance(data, dict) and isinstance(data.get("conversations"), list):
        data = data["conversations"]
    elif isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise FileFormatError("expected a conversation object, a list, or {\"conversations\": [...]}")
    return [_json_conversation(c) for c in data]


# ---------------------------------------------------------------- CSV
# One row per message. Rows sharing conversation_id form one conversation,
# in file order. Conversation-level columns are read from the first row that has them.

CSV_REQUIRED = {"conversation_id", "speaker", "text"}


def parse_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise FileFormatError("CSV file is empty")
    headers = {h.strip().lower() for h in reader.fieldnames if h}
    missing = CSV_REQUIRED - headers
    if missing:
        raise FileFormatError(f"CSV is missing required columns: {', '.join(sorted(missing))}")

    convs: dict[str, dict] = {}
    for row in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        cid = row.get("conversation_id")
        if not cid:
            raise FileFormatError(f"row {reader.line_num}: conversation_id is empty")
        conv = convs.setdefault(cid, {"external_id": cid, "messages": []})
        for field in ("channel", "subject", "customer_name", "agent_email"):
            if row.get(field) and not conv.get(field):
                conv[field] = row[field]
        conv["messages"].append({
            "speaker_role": row.get("speaker"),
            "speaker_name": row.get("speaker_name"),
            "timestamp": row.get("timestamp"),
            "text": row.get("text", ""),
        })
    return list(convs.values())


# ---------------------------------------------------------------- TXT
# Conversations separated by a line of --- or ===. Optional header lines first:
#   Conversation-ID: X / Channel: phone / Agent-Email: a@b.com / Customer-Name: N / Subject: S / Started-At: T
# Then message lines:  [2026-11-02 10:01:05] Agent (Priya): text      (timestamp and name optional)
# Lines that do not start a new message continue the previous one (multi-line emails).

_SEPARATOR = re.compile(r"^\s*(-{3,}|={3,}).*$")
_HEADER = re.compile(r"^\s*(conversation-id|channel|agent-email|customer-name|subject|started-at)\s*:\s*(.*)$", re.I)
_MESSAGE = re.compile(
    r"^\s*(?:\[(?P<ts>[^\]]+)\]\s*)?(?P<role>" + "|".join(sorted(SPEAKER_ALIASES, key=len, reverse=True)) +
    r")(?:\s*\((?P<name>[^)]*)\))?\s*:\s*(?P<text>.*)$",
    re.I,
)
_HEADER_FIELDS = {"conversation-id": "external_id", "channel": "channel", "agent-email": "agent_email",
                  "customer-name": "customer_name", "subject": "subject", "started-at": "started_at"}


def _parse_txt_block(lines: list[str], block_no: int) -> dict:
    conv: dict = {"messages": []}
    current: dict | None = None
    for raw in lines:
        line = raw.rstrip()
        if current is None:
            if not line.strip():
                continue
            if h := _HEADER.match(line):
                conv[_HEADER_FIELDS[h.group(1).lower()]] = h.group(2).strip()
                continue
        if m := _MESSAGE.match(line):
            current = {"speaker_role": m.group("role"), "speaker_name": m.group("name"),
                       "timestamp": m.group("ts"), "text": m.group("text")}
            conv["messages"].append(current)
        elif current is not None:
            current["text"] += "\n" + line
        else:
            raise FileFormatError(f"conversation {block_no}: unrecognised line before first message: '{line[:80]}'")
    for msg in conv["messages"]:
        msg["text"] = msg["text"].strip()
    return conv


def parse_txt(text: str) -> list[dict]:
    blocks: list[list[str]] = [[]]
    for line in text.splitlines():
        if _SEPARATOR.match(line):
            blocks.append([])
        else:
            blocks[-1].append(line)
    blocks = [b for b in blocks if any(l.strip() for l in b)]
    if not blocks:
        raise FileFormatError("TXT file has no conversations")
    return [_parse_txt_block(b, i + 1) for i, b in enumerate(blocks)]


PARSERS = {"json": parse_json, "csv": parse_csv, "txt": parse_txt}
