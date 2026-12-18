"""
API tests. They run fully offline: hash embeddings, in-memory vectors,
local files and the extractive writer. No Google Cloud account needed.

    pip install -r requirements.txt pytest reportlab
    pytest -q
"""

import io

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_FILES_DIR", str(tmp_path))
    with TestClient(app) as c:  # runs the lifespan: builds the pipeline, seeds the samples
        yield c


def ask(client, q):
    r = client.post("/api/ask", json={"question": q})
    assert r.status_code == 200, r.text
    return r.json()


def test_health_and_info(client):
    assert client.get("/health").json() == {"status": "ok"}
    info = client.get("/api/info").json()
    assert info["documents"] == 6 and info["chunks"] > 10
    assert info["backends"]["llm"].startswith("offline")


def test_ui_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "AskDocs" in r.text


def test_answer_cites_the_right_document(client):
    r = ask(client, "How do I roll back a bad Cloud Run release?")
    assert "[" in r["answer"]
    assert r["sources"][0]["doc_name"] == "01-cloud-run-basics.md"
    assert any(s["cited"] for s in r["sources"])
    assert set(r["timings_ms"]) == {"embed_query", "search", "generate"}


def test_off_topic_question_says_not_found(client):
    r = ask(client, "What is the capital of France?")
    assert r["answer"].startswith("I couldn't find that")
    assert r["sources"] == []


def test_upload_ask_and_delete_a_text_file(client):
    text = b"# Leave policy\n\nEmployees get 24 days of paid leave per year. Unused leave expires on 31 March.\n"
    up = client.post("/api/documents", files={"file": ("leave-policy.md", text, "text/markdown")})
    assert up.status_code == 201, up.text
    body = up.json()
    assert body["chunks"] == 1 and body["uri"].startswith("file://")
    r = ask(client, "How many days of paid leave do employees get?")
    assert r["sources"][0]["doc_name"] == "leave-policy.md"
    assert "24 days" in r["answer"]
    # duplicate names are refused
    assert client.post("/api/documents", files={"file": ("leave-policy.md", text, "text/markdown")}).status_code == 409
    d = client.delete(f"/api/documents/{body['id']}")
    assert d.status_code == 200 and d.json()["chunks_deleted"] == 1
    assert client.delete(f"/api/documents/{body['id']}").status_code == 404


def test_pdf_upload(client):
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(72, 720, "Expense policy: meals while travelling are reimbursed up to 1,500 rupees per day.")
    pdf.save()
    up = client.post("/api/documents", files={"file": ("expenses.pdf", buf.getvalue(), "application/pdf")})
    assert up.status_code == 201, up.text
    r = ask(client, "How much are travel meals reimbursed per day?")
    assert r["sources"][0]["doc_name"] == "expenses.pdf"


def test_bad_uploads(client):
    assert client.post("/api/documents", files={"file": ("a.docx", b"x" * 100, "application/octet-stream")}).status_code == 415
    assert client.post("/api/documents", files={"file": ("empty.txt", b"   ", "text/plain")}).status_code == 400
    big = b"a " * int(config.MAX_UPLOAD_MB * 1024 * 1024)
    assert client.post("/api/documents", files={"file": ("big.txt", big, "text/plain")}).status_code == 413


def test_question_validation(client):
    assert client.post("/api/ask", json={"question": "hi"}).status_code == 422
    assert client.post("/api/ask", json={"question": "valid question", "top_k": 50}).status_code == 422


def test_seed_is_idempotent(client):
    assert client.post("/api/seed").json() == {"loaded": [], "chunks": 0}


def test_admin_token_protects_changes(client, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_TOKEN", "s3cret")
    files = {"file": ("note.txt", b"Some text that is long enough to index.", "text/plain")}
    assert client.post("/api/documents", files=files).status_code == 401
    ok = client.post("/api/documents", files=files, headers={"X-Admin-Token": "s3cret"})
    assert ok.status_code == 201
    assert client.get("/api/info").json()["admin_token_required"] is True
    # asking stays open
    assert client.post("/api/ask", json={"question": "What is Cloud Run?"}).status_code == 200
