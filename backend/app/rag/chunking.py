"""Heading-aware chunking.

1. Split the document into sections on Markdown headings, tracking the heading path.
2. Pack paragraphs into chunks of up to `max_chars`. Never split mid-sentence unless a
   single sentence is longer than the limit.
3. Start each chunk with the tail of the previous one (`overlap_chars`) so a rule that
   straddles a boundary still appears whole in at least one chunk.

Each chunk keeps its section path; at embedding time it is prefixed with
"<document title> > <section>" so a chunk saying "within 30 days" still carries
*what* is within 30 days.
"""
import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass
class Chunk:
    seq: int
    text: str
    section: str | None


def _sections(text: str) -> list[tuple[str | None, str]]:
    path: list[str] = []
    out: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in text.split("\n"):
        m = _HEADING.match(line)
        if m:
            level = len(m.group(1))
            path = path[: level - 1] + [m.group(2)]
            out.append((" > ".join(path), []))
        else:
            out[-1][1].append(line)
    return [(sec, "\n".join(lines).strip()) for sec, lines in out if "\n".join(lines).strip()]


def _pieces(body: str, max_chars: int) -> list[str]:
    """Paragraphs; any paragraph longer than max_chars is split into sentences (or hard-cut)."""
    pieces: list[str] = []
    for para in re.split(r"\n\s*\n", body):
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_chars:
            pieces.append(para)
            continue
        for sent in _SENTENCE_END.split(para):
            while len(sent) > max_chars:
                pieces.append(sent[:max_chars])
                sent = sent[max_chars:]
            if sent.strip():
                pieces.append(sent.strip())
    return pieces


def _tail(text: str, n: int) -> str:
    """Last ~n chars, starting at a sentence or word boundary."""
    if n <= 0 or len(text) <= n:
        return ""
    tail = text[-n:]
    m = _SENTENCE_END.search(tail)
    if m:
        return tail[m.end():]
    space = tail.find(" ")
    return tail[space + 1:] if space != -1 else tail


def chunk_text(text: str, max_chars: int = 1200, overlap_chars: int = 150) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section, body in _sections(text):
        current = ""
        for piece in _pieces(body, max_chars):
            candidate = f"{current}\n\n{piece}" if current else piece
            if len(candidate) <= max_chars:
                current = candidate
                continue
            chunks.append(Chunk(len(chunks), current, section))
            overlap = _tail(current, overlap_chars)
            current = f"{overlap} {piece}".strip() if overlap and len(overlap) + len(piece) + 1 <= max_chars else piece
        if current:
            chunks.append(Chunk(len(chunks), current, section))
    return chunks


def embedding_input(title: str, section: str | None, text: str) -> str:
    header = f"{title} > {section}" if section else title
    return f"{header}\n{text}"
