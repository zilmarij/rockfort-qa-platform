"""Parser + normalization unit tests (no database)."""
from datetime import timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.models import Channel, SpeakerRole
from app.services.ingestion.normalized import NormalizedConversation
from app.services.ingestion.parsers import FileFormatError, parse_csv, parse_json, parse_txt

SAMPLES = Path(__file__).resolve().parent.parent / "sample_data" / "conversations"


def _norm(raw):
    return [NormalizedConversation.model_validate(r) for r in raw]


def test_json_sample():
    convs = _norm(parse_json((SAMPLES / "acme_chats.json").read_text()))
    assert len(convs) == 2
    assert convs[1].channel == Channel.CHAT  # "live chat" alias
    first = convs[0]
    assert first.external_id == "ACME-CHAT-1001"
    assert first.agent_email == "agent1@acme-retail.com"
    assert [m.speaker_role for m in first.messages] == [SpeakerRole.CUSTOMER, SpeakerRole.AGENT] * 2
    assert first.started_at == first.messages[0].timestamp  # derived from first message


def test_json_single_object_and_unknown_fields_kept():
    raw = parse_json('{"id": "X1", "channel": "email", "priority": "high",'
                     ' "messages": [{"role": "client", "content": "hi"}]}')
    conv = _norm(raw)[0]
    assert conv.external_id == "X1"
    assert conv.metadata == {"priority": "high"}
    assert conv.messages[0].speaker_role == SpeakerRole.CUSTOMER


def test_csv_groups_rows_into_conversations_in_order():
    convs = _norm(parse_csv((SAMPLES / "acme_calls.csv").read_text()))
    assert [c.external_id for c in convs] == ["ACME-CALL-2001", "ACME-CALL-2002"]
    call = convs[0]
    assert call.channel == Channel.PHONE
    assert call.customer_name == "Vikram Singh"          # carried from first row
    assert len(call.messages) == 3
    assert "outside it" in call.messages[2].text         # quoted comma survives
    assert call.messages[0].timestamp.tzinfo == timezone.utc  # naive -> UTC


def test_txt_headers_and_multiline_email_bodies():
    convs = _norm(parse_txt((SAMPLES / "acme_emails.txt").read_text()))
    assert len(convs) == 2
    email = convs[0]
    assert email.channel == Channel.EMAIL and email.subject == "Warranty claim for vacuum cleaner"
    assert len(email.messages) == 2
    assert email.messages[0].speaker_name == "Kabir Shah"
    assert "stopped working after 8 months" in email.messages[0].text
    assert email.messages[0].text.endswith("Kabir")      # continuation lines kept
    assert convs[1].messages[0].speaker_name is None      # name is optional


def test_same_conversation_in_two_formats_has_same_hash():
    as_json = _norm(parse_json('{"channel": "chat", "messages": ['
                               '{"speaker": "customer", "timestamp": "2026-01-01T10:00:00Z", "text": "Hi  there"},'
                               '{"speaker": "agent", "timestamp": "2026-01-01T10:01:00Z", "text": "Hello"}]}'))[0]
    as_csv = _norm(parse_csv("conversation_id,channel,timestamp,speaker,text\n"
                             "c1,chat,2026-01-01 10:00:00,customer,Hi there\n"
                             "c1,chat,2026-01-01 10:01:00,agent,Hello\n"))[0]
    assert as_json.content_hash() == as_csv.content_hash()


@pytest.mark.parametrize("parser, text", [
    (parse_json, "{not json"),
    (parse_json, "42"),
    (parse_csv, "conversation_id,text\nc1,hello\n"),          # missing 'speaker' column
    (parse_csv, ""),
    (parse_txt, "   \n\n"),
    (parse_txt, "Channel: chat\nthis is not a message line\nAgent: hi"),
])
def test_file_level_errors(parser, text):
    with pytest.raises(FileFormatError):
        parser(text)


@pytest.mark.parametrize("raw, fragment", [
    ({"channel": "fax", "messages": [{"speaker_role": "agent", "text": "x"}]}, "unknown channel"),
    ({"channel": "chat", "messages": [{"speaker_role": "manager", "text": "x"}]}, "unknown speaker"),
    ({"channel": "chat", "messages": []}, "at least 1"),
    ({"channel": "chat", "messages": [{"speaker_role": "agent", "text": "   "}]}, "at least 1 character"),
    ({"channel": "chat", "messages": [{"speaker_role": "agent", "text": "x", "timestamp": "yesterday"}]},
     "unrecognised timestamp"),
])
def test_conversation_level_validation(raw, fragment):
    with pytest.raises(ValidationError) as e:
        NormalizedConversation.model_validate(raw)
    assert fragment in str(e.value)
