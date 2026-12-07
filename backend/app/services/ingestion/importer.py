"""Import a file into one organization.

Flow: detect format -> parse -> per conversation: validate, dedupe, link agent -> insert.
One bad conversation never blocks the rest of the file; it is recorded on the ImportBatch.
"""
import uuid

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import Role
from app.models import AuditLog, Conversation, ImportBatch, Message, SourceFormat, User
from app.services.ingestion.normalized import NormalizedConversation
from app.services.ingestion.parsers import PARSERS, FileFormatError

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_CONVERSATIONS_PER_FILE = 1000


def detect_format(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in PARSERS:
        raise FileFormatError("unsupported file type; upload .json, .csv or .txt")
    return ext


def _validation_message(e: ValidationError) -> str:
    parts = []
    for err in e.errors()[:5]:
        loc = ".".join(str(x) for x in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts)


def save_conversation(db: Session, org_id: uuid.UUID, conv: NormalizedConversation, *, source: SourceFormat,
                      agent_id: uuid.UUID | None, batch_id: uuid.UUID | None, content_hash: str) -> Conversation:
    row = Conversation(
        org_id=org_id, external_id=conv.external_id, channel=conv.channel, subject=conv.subject,
        customer_name=conv.customer_name, agent_id=agent_id, agent_ref=conv.agent_email,
        started_at=conv.started_at, ended_at=conv.ended_at, source_format=source,
        import_batch_id=batch_id, content_hash=content_hash, message_count=len(conv.messages),
        metadata_=conv.metadata,
    )
    row.messages = [
        Message(org_id=org_id, seq=i, speaker_role=m.speaker_role, speaker_name=m.speaker_name,
                timestamp=m.timestamp, text=m.text)
        for i, m in enumerate(conv.messages)
    ]
    db.add(row)
    return row


def import_file(db: Session, *, org_id: uuid.UUID, uploaded_by: uuid.UUID | None, filename: str, data: bytes,
                default_channel: str | None = None) -> ImportBatch:
    fmt = detect_format(filename)
    if len(data) > MAX_FILE_BYTES:
        raise FileFormatError(f"file too large (max {MAX_FILE_BYTES // (1024 * 1024)} MB)")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise FileFormatError("file must be UTF-8 encoded") from e

    sniff_warning = None
    if fmt == "txt" and text.lstrip()[:1] in ("{", "["):
        # A .txt file that actually contains JSON (common when files are renamed or exported):
        # parse it as JSON instead of failing on the first line.
        try:
            raw_items = PARSERS["json"](text)
            fmt, sniff_warning = "json", "file has a .txt extension but contains JSON; it was imported as JSON"
        except FileFormatError:
            raw_items = PARSERS["txt"](text)
    else:
        raw_items = PARSERS[fmt](text)
    if len(raw_items) > MAX_CONVERSATIONS_PER_FILE:
        raise FileFormatError(f"too many conversations in one file (max {MAX_CONVERSATIONS_PER_FILE})")

    batch = ImportBatch(org_id=org_id, uploaded_by=uploaded_by, filename=filename[:255],
                        source_format=SourceFormat(fmt), total=len(raw_items), errors=[], warnings=[])
    db.add(batch)
    db.flush()

    # Agents can only be linked to support agents of THIS org (never another tenant's user).
    agents = {
        email.lower(): uid
        for uid, email in db.execute(
            select(User.id, User.email).where(User.org_id == org_id, User.role == Role.SUPPORT_AGENT)
        )
    }
    existing_hashes = set(db.scalars(select(Conversation.content_hash).where(Conversation.org_id == org_id)))
    existing_ext_ids = set(db.scalars(
        select(Conversation.external_id).where(Conversation.org_id == org_id, Conversation.external_id.is_not(None))
    ))

    errors, warnings = [], ([{"index": -1, "warning": sniff_warning}] if sniff_warning else [])
    for index, raw in enumerate(raw_items):
        if default_channel and not raw.get("channel"):
            raw["channel"] = default_channel
        ref = {"index": index, "external_id": raw.get("external_id")}
        try:
            conv = NormalizedConversation.model_validate(raw)
        except ValidationError as e:
            errors.append({**ref, "error": _validation_message(e)})
            continue

        h = conv.content_hash()
        if h in existing_hashes:
            batch.duplicates += 1
            continue
        if conv.external_id and conv.external_id in existing_ext_ids:
            errors.append({**ref, "error": "external_id already used by a different conversation"})
            continue

        agent_id = None
        if conv.agent_email:
            agent_id = agents.get(conv.agent_email.lower())
            if agent_id is None:
                warnings.append({**ref, "warning": f"agent '{conv.agent_email}' is not a support agent in "
                                                   "this organization; conversation left unassigned"})
        else:
            warnings.append({**ref, "warning": "no agent given; conversation left unassigned"})

        save_conversation(db, org_id, conv, source=SourceFormat(fmt), agent_id=agent_id,
                          batch_id=batch.id, content_hash=h)
        existing_hashes.add(h)
        if conv.external_id:
            existing_ext_ids.add(conv.external_id)
        batch.imported += 1

    batch.failed = len(errors)
    batch.errors = errors
    batch.warnings = warnings
    db.add(AuditLog(actor_user_id=uploaded_by, org_id=org_id, action="conversation.import",
                    detail={"batch_id": str(batch.id), "filename": filename, "imported": batch.imported,
                            "duplicates": batch.duplicates, "failed": batch.failed}))
    db.commit()
    return batch
