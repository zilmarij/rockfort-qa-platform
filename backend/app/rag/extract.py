"""Text extraction for knowledge-base uploads: PDF, DOCX, Markdown, TXT.

DOCX headings are converted to Markdown headings so the chunker can keep
section context ("Refund Policy > Damaged items") for every format.
"""
import io
import zipfile


class ExtractionError(ValueError):
    pass


SUPPORTED = {"pdf", "docx", "md", "markdown", "txt"}


def file_extension(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in SUPPORTED:
        raise ExtractionError("unsupported file type; upload .pdf, .docx, .md or .txt")
    return "md" if ext == "markdown" else ext


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionError("encrypted PDFs are not supported")
        return "\n\n".join((page.extract_text() or "").strip() for page in reader.pages)
    except PdfReadError as e:
        raise ExtractionError(f"could not read PDF: {e}") from e


def _docx(data: bytes) -> str:
    import docx
    from docx.opc.exceptions import PackageNotFoundError

    try:
        document = docx.Document(io.BytesIO(data))
    except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError) as e:
        raise ExtractionError("could not read DOCX file") from e
    lines: list[str] = []
    for p in document.paragraphs:
        text = p.text.strip()
        if not text:
            continue
        style = (p.style.name or "").lower() if p.style is not None else ""
        if style.startswith("heading"):
            level = int(style.split()[-1]) if style.split()[-1].isdigit() else 1
            lines.append(f"{'#' * min(level, 3)} {text}")
        elif style == "title":
            lines.append(f"# {text}")
        else:
            lines.append(text)
        lines.append("")
    for table in document.tables:
        for row in table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
        lines.append("")
    return "\n".join(lines)


def extract_text(filename: str, data: bytes) -> tuple[str, str]:
    """Returns (text, normalized_extension)."""
    ext = file_extension(filename)
    if ext == "pdf":
        text = _pdf(data)
    elif ext == "docx":
        text = _docx(data)
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise ExtractionError("text files must be UTF-8 encoded") from e
    text = text.replace("\r\n", "\n").replace("\x00", "").strip()
    if len(text) < 20:
        raise ExtractionError("no extractable text found (scanned/image-only documents are not supported)")
    return text, ext
