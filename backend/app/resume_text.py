"""Pull plain text out of an uploaded resume or LinkedIn profile PDF (FB-1, COACH-1).

Everything happens in memory: Cloud Run has no disk worth keeping.
"""

import io
import re
import zipfile

MAX_BYTES = 5 * 1024 * 1024
MAX_CHARS = 30_000


class UnreadableFile(ValueError):
    """The file isn't a resume we can read. The message is shown to the user."""


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001
                raise UnreadableFile(
                    "This PDF is password protected. Save a copy without a password."
                ) from exc
        pages = [page.extract_text() or "" for page in reader.pages[:10]]
        # Hyperlinks often hide behind words like "LinkedIn" or "GitHub"; list their targets.
        links: list[str] = []
        for page in reader.pages[:10]:
            for annot in page.get("/Annots") or []:
                uri = (annot.get_object().get("/A") or {}).get("/URI")
                if isinstance(uri, str) and uri not in links:
                    links.append(uri)
    except UnreadableFile:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise UnreadableFile("This PDF couldn't be read. Try exporting it again.") from exc
    text = "\n".join(pages)
    if links:
        text += "\n\nLinks in the document:\n" + "\n".join(links)
    return text


def _docx(data: bytes) -> str:
    from docx import Document

    try:
        doc = Document(io.BytesIO(data))
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise UnreadableFile("This Word file couldn't be read. Save it again as .docx.") from exc
    lines = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            lines.append(" | ".join(dict.fromkeys(c for c in cells if c)))
    links = [
        rel.target_ref
        for rel in doc.part.rels.values()
        if "hyperlink" in rel.reltype and rel.is_external
    ]
    text = "\n".join(lines)
    if links:
        text += "\n\nLinks in the document:\n" + "\n".join(dict.fromkeys(links))
    return text


def extract_text(filename: str, data: bytes) -> str:
    """Return the text of a PDF, DOCX or TXT file, tidied, or raise UnreadableFile."""
    if not data:
        raise UnreadableFile("The file is empty.")
    if len(data) > MAX_BYTES:
        raise UnreadableFile("The file is over 5 MB. A resume should be much smaller.")
    name = filename.lower()
    if data.startswith(b"%PDF") or name.endswith(".pdf"):
        text = _pdf(data)
    elif data.startswith(b"PK") and name.endswith(".docx"):
        text = _docx(data)
    elif name.endswith(".doc"):
        raise UnreadableFile("Old .doc files aren't supported. Save it as .docx or PDF.")
    elif name.endswith((".txt", ".md")):
        text = data.decode("utf-8", errors="replace")
    else:
        raise UnreadableFile("Upload a PDF or Word (.docx) file.")
    text = text.replace("\x00", "").replace("\r", "")
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()
    if len(text) < 40:
        raise UnreadableFile(
            "No text found. If this PDF is a scanned image, export the resume from Word or "
            "Google Docs instead."
        )
    return text[:MAX_CHARS]
