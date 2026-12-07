"""Unit tests for extraction, chunking, sparse vectors and the AI retry policy."""
import io

import pytest

from app.ai.retry import AIProviderError, with_retries
from app.rag.chunking import chunk_text, embedding_input
from app.rag.extract import ExtractionError, extract_text
from app.rag.sparse import sparse_vector, tokenize


def make_pdf(text: str) -> bytes:
    """Minimal valid one-page PDF (no extra dependency needed)."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, obj in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return out.getvalue()


def make_docx() -> bytes:
    import docx

    d = docx.Document()
    d.add_heading("Returns Policy", level=1)
    d.add_paragraph("Items can be returned within 30 days of delivery.")
    d.add_heading("Exceptions", level=2)
    d.add_paragraph("Gift cards cannot be refunded.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ extraction

def test_extract_pdf():
    text, ext = extract_text("policy.pdf", make_pdf("Refunds are issued within 5 to 7 business days."))
    assert ext == "pdf" and "5 to 7 business days" in text


def test_extract_docx_keeps_headings_as_markdown():
    text, ext = extract_text("policy.docx", make_docx())
    assert ext == "docx"
    assert "# Returns Policy" in text and "## Exceptions" in text
    sections = {c.section for c in chunk_text(text)}
    assert "Returns Policy > Exceptions" in sections


@pytest.mark.parametrize("name, data", [
    ("x.exe", b"whatever content here"),
    ("x.txt", b"short"),
    ("x.txt", b"\xff\xfe\xfa invalid utf8 \xff"),
    ("x.pdf", b"not really a pdf at all, just bytes"),
    ("x.docx", b"not a zip file either, nothing to see"),
])
def test_extract_rejects_bad_input(name, data):
    with pytest.raises(ExtractionError):
        extract_text(name, data)


# ------------------------------------------------------------------ chunking

def test_chunks_keep_heading_path():
    text = "# Refund Policy\n\nIntro.\n\n## Timelines\n\nRefunds take 5 to 7 business days.\n\n# Other\n\nMisc."
    chunks = chunk_text(text)
    assert [(c.section, c.text) for c in chunks] == [
        ("Refund Policy", "Intro."),
        ("Refund Policy > Timelines", "Refunds take 5 to 7 business days."),
        ("Other", "Misc."),
    ]
    assert embedding_input("Acme Refunds", chunks[1].section, chunks[1].text).startswith(
        "Acme Refunds > Refund Policy > Timelines\n")


def test_long_text_is_split_within_limit_with_overlap():
    sentences = [f"Rule number {i} says customers must wait {i} days before escalation." for i in range(60)]
    text = "## Escalations\n\n" + " ".join(sentences)
    chunks = chunk_text(text, max_chars=400, overlap_chars=80)
    assert len(chunks) > 3
    assert all(len(c.text) <= 400 for c in chunks)
    assert all(c.section == "Escalations" for c in chunks)
    assert [c.seq for c in chunks] == list(range(len(chunks)))
    # overlap: each chunk starts with the end of the previous one
    for prev, nxt in zip(chunks, chunks[1:]):
        first_sentence = nxt.text.split(". ")[0]
        assert first_sentence in prev.text
    # nothing lost
    joined = " ".join(c.text for c in chunks)
    assert all(s.rstrip(".") in joined for s in sentences)


def test_empty_sections_produce_no_chunks():
    chunks = chunk_text("# Title\n\n\n\n## Empty section\n\n# Another\n\nText here.")
    assert [(c.section, c.text) for c in chunks] == [("Another", "Text here.")]


# ------------------------------------------------------------------ sparse

def test_sparse_vector_is_deterministic_and_skips_stopwords():
    assert tokenize("The refund is within 30 days") == ["refund", "within", "30", "days"]
    a, b = sparse_vector("refund refund policy"), sparse_vector("refund refund policy")
    assert a == b
    assert len(a[0]) == 2 and max(a[1]) > 1.0  # repeated term gets a higher weight


# ------------------------------------------------------------------ retry policy

def test_retry_recovers_from_rate_limit():
    calls, sleeps = [], []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise AIProviderError("429", retryable=True, status=429)
        return "ok"

    assert with_retries(flaky, max_retries=4, sleep=sleeps.append) == "ok"
    assert len(calls) == 3 and len(sleeps) == 2 and sleeps[1] > sleeps[0] * 0.9


def test_retry_does_not_retry_permanent_errors():
    calls = []

    def bad_request():
        calls.append(1)
        raise AIProviderError("400 invalid", retryable=False, status=400)

    with pytest.raises(AIProviderError):
        with_retries(bad_request, max_retries=4, sleep=lambda _: None)
    assert len(calls) == 1


def test_retry_gives_up_after_max():
    calls = []

    def always_429():
        calls.append(1)
        raise AIProviderError("429", retryable=True, status=429)

    with pytest.raises(AIProviderError):
        with_retries(always_429, max_retries=2, sleep=lambda _: None)
    assert len(calls) == 3
