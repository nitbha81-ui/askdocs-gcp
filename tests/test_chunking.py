from app.chunking import chunk_text
from app.extract import ExtractError, extract_text

import pytest


def test_chunks_respect_size_and_overlap():
    text = "# Title\n\n" + "\n\n".join(f"Paragraph {i}. " + "word " * 40 for i in range(12))
    chunks = chunk_text(text, max_chars=600, overlap=100)
    assert len(chunks) > 3
    assert all(len(c["text"]) <= 700 for c in chunks)
    # each chunk after the first starts with text carried over from the previous one
    assert chunks[1]["text"][:30] in chunks[0]["text"]
    assert [c["index"] for c in chunks] == list(range(len(chunks)))


def test_chunks_remember_their_heading():
    text = "# Guide\n\nIntro text here.\n\n## Rollbacks\n\n" + ("Route traffic back. " * 60)
    chunks = chunk_text(text, max_chars=400, overlap=50)
    assert chunks[0]["heading"] == "Guide"
    assert chunks[-1]["heading"] == "Rollbacks"


def test_unsupported_and_empty_files():
    with pytest.raises(ExtractError):
        extract_text("a.docx", b"data")
    with pytest.raises(ExtractError):
        extract_text("a.txt", b"  ")
