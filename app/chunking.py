"""
chunking.py - split a document into overlapping chunks
======================================================
Retrieval works on chunks, not whole documents: a question is matched to the
few passages that answer it, and only those go into the prompt.

Strategy (simple and good enough for course notes, policies and manuals):
  1. Split on blank lines into paragraphs; keep Markdown headings with what follows.
  2. Pack paragraphs into chunks of about CHUNK_CHARS characters.
  3. Start each new chunk with the last CHUNK_OVERLAP characters of the previous
     one, so a sentence cut at a boundary still appears whole somewhere.
  4. Remember the nearest heading, so a chunk knows which section it came from.
"""

import re


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def chunk_text(text: str, max_chars: int = 900, overlap: int = 150) -> list[dict]:
    chunks: list[dict] = []
    current, heading, current_heading = "", "", ""

    def flush():
        nonlocal current
        body = current.strip()
        if body:
            chunks.append({"index": len(chunks), "heading": current_heading, "text": body})
        current = body[-overlap:] if overlap and body else ""
        if current and " " in current:  # don't start mid-word
            current = current[current.index(" ") + 1:].lstrip(" .,;:)]")

    for para in _paragraphs(text):
        if para.startswith("#"):
            heading = para.lstrip("#").strip().split("\n")[0]
        # a single huge paragraph: cut it at sentence ends
        pieces = [para] if len(para) <= max_chars else re.split(r"(?<=[.!?])\s+", para)
        for piece in pieces:
            if len(current) + len(piece) + 2 > max_chars and current.strip():
                flush()
                current_heading = heading
            if not chunks and not current:
                current_heading = heading
            current = f"{current}\n\n{piece}" if current else piece
    if current.strip() and (not chunks or not chunks[-1]["text"].endswith(current.strip())):
        flush()
    return chunks
