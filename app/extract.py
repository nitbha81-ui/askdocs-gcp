"""
extract.py - turn an uploaded file into plain text
==================================================
Supported: .pdf (text-based, not scanned images), .txt, .md
"""

import io

from pypdf import PdfReader

SUPPORTED = {".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown"}


class ExtractError(ValueError):
    pass


def extension(filename: str) -> str:
    name = filename.lower()
    return name[name.rfind("."):] if "." in name else ""


def extract_text(filename: str, data: bytes) -> str:
    ext = extension(filename)
    if ext not in SUPPORTED:
        raise ExtractError(f"Unsupported file type '{ext or filename}'. Use PDF, TXT or MD.")
    if ext == ".pdf":
        try:
            reader = PdfReader(io.BytesIO(data))
            pages = [(page.extract_text() or "") for page in reader.pages]
        except Exception as exc:  # pypdf raises many different errors for broken files
            raise ExtractError(f"Could not read the PDF: {exc}") from exc
        text = "\n\n".join(p.strip() for p in pages if p.strip())
    else:
        text = data.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").strip()
    if len(text) < 20:
        raise ExtractError("No text found. Scanned PDFs (images of text) aren't supported in this demo.")
    return text
