"""
Tests for the Google Cloud adapters, with fake clients standing in for
Vertex AI, Firestore and Cloud Storage. They check what we SEND (models, task
types, dimensions, distance measure) and how we READ the responses.
"""

from types import SimpleNamespace as NS

import pytest
from google.genai import errors

from app.embeddings import EmbeddingError, VertexEmbedder
from app.filestore import GcsFiles
from app.llm import GeminiWriter, LLMError, build_prompt
from app.vectorstore import FirestoreStore


# ---------------------------------------------------------------- Vertex AI
class FakeModels:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def embed_content(self, model, contents, config):
        self.calls.append((model, contents, config.task_type, config.output_dimensionality))
        if self.fail:
            raise self.fail
        return NS(embeddings=[NS(values=[3.0, 4.0] + [0.0] * (config.output_dimensionality - 2))])

    def generate_content(self, model, contents, config):
        self.calls.append((model, contents, config.system_instruction))
        if self.fail:
            raise self.fail
        return NS(text="Use update-traffic [1].", usage_metadata=NS(prompt_token_count=900, candidates_token_count=40, thoughts_token_count=0))


def test_vertex_embedder_uses_task_types_and_normalises():
    models = FakeModels()
    emb = VertexEmbedder("p", "us-central1", "gemini-embedding-001", 768, client=NS(models=models))
    docs = emb.embed_documents(["a", "b", "c"])
    q = emb.embed_query("question")
    assert len(docs) == 3 and len(q) == 768
    assert abs(q[0] - 0.6) < 1e-9 and abs(q[1] - 0.8) < 1e-9  # (3,4) normalised
    tasks = sorted(c[2] for c in models.calls)
    assert tasks == ["RETRIEVAL_DOCUMENT"] * 3 + ["RETRIEVAL_QUERY"]
    assert all(c[0] == "gemini-embedding-001" and c[3] == 768 for c in models.calls)


def test_vertex_embedder_turns_api_errors_into_embedding_errors():
    err = errors.ClientError(403, {"error": {"code": 403, "message": "Permission denied", "status": "PERMISSION_DENIED"}})
    emb = VertexEmbedder("p", "l", "m", 8, client=NS(models=FakeModels(fail=err)))
    with pytest.raises(EmbeddingError, match="403"):
        emb.embed_query("x")


def test_gemini_writer_sends_grounded_prompt_and_reads_usage():
    models = FakeModels()
    w = GeminiWriter("p", "global", "gemini-3.5-flash-lite", client=NS(models=models))
    out = w.answer("How to roll back?", [{"doc_name": "a.md", "heading": "Rollbacks", "text": "Use update-traffic."}])
    assert out["text"] == "Use update-traffic [1]."
    assert out["usage"] == {"input_tokens": 900, "output_tokens": 40, "thinking_tokens": 0}
    model, prompt, system = models.calls[0]
    assert model == "gemini-3.5-flash-lite" and "[1] (a.md › Rollbacks)" in prompt and "ONLY" in system


def test_gemini_writer_errors():
    err = errors.ClientError(404, {"error": {"code": 404, "message": "model not found", "status": "NOT_FOUND"}})
    w = GeminiWriter("p", "global", "gemini-x", client=NS(models=FakeModels(fail=err)))
    with pytest.raises(LLMError, match="404"):
        w.answer("q", [{"doc_name": "a", "text": "t"}])


def test_prompt_numbers_sources_in_order():
    p = build_prompt("Q?", [{"doc_name": "a", "text": "one"}, {"doc_name": "b", "heading": "H", "text": "two"}])
    assert p.index("[1] (a)") < p.index("[2] (b › H)") < p.index("QUESTION: Q?")


# ---------------------------------------------------------------- Firestore
class FakeSnap:
    def __init__(self, data, id_="x"):
        self._d, self.id = data, id_

    def to_dict(self):
        return dict(self._d)


class FakeCollection:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def document(self, id_=None):
        return NS(id=id_ or f"auto{len(self.db.writes)}", path=f"{self.name}/{id_}")

    def find_nearest(self, **kw):
        self.db.vector_query = kw
        return NS(get=lambda: [FakeSnap({"doc_id": "d1", "doc_name": "a.md", "heading": "H", "index": 0,
                                         "text": "hello", "embedding": [0.1], "distance": 0.25})])


class FakeBatch:
    def __init__(self, db):
        self.db = db

    def set(self, ref, data):
        self.db.writes.append((ref.path, data))

    def commit(self):
        self.db.commits += 1


class FakeDB:
    def __init__(self):
        self.writes, self.commits, self.vector_query = [], 0, None

    def collection(self, name):
        return FakeCollection(self, name)

    def batch(self):
        return FakeBatch(self)


def test_firestore_add_document_writes_vectors_then_the_document_row():
    from google.cloud.firestore_v1.vector import Vector

    db = FakeDB()
    store = FirestoreStore("p", "(default)", client=db)
    doc_id = store.add_document({"id": "d1", "name": "a.md", "uri": "gs://b/a.md"},
                                [{"index": 0, "heading": "", "text": "t0"}, {"index": 1, "heading": "", "text": "t1"}],
                                [[0.1, 0.2], [0.3, 0.4]])
    assert doc_id == "d1" and db.commits == 1
    chunk_writes = [w for w in db.writes if w[0].startswith("chunks/")]
    assert len(chunk_writes) == 2 and isinstance(chunk_writes[0][1]["embedding"], Vector)
    assert db.writes[-1][0] == "documents/d1" and db.writes[-1][1]["chunks"] == 2


def test_firestore_search_uses_cosine_and_converts_distance_to_score():
    from google.cloud.firestore_v1.base_vector_query import DistanceMeasure

    db = FakeDB()
    hits = FirestoreStore("p", "(default)", client=db).search([0.1, 0.2], 4)
    q = db.vector_query
    assert q["vector_field"] == "embedding" and q["limit"] == 4
    assert q["distance_measure"] == DistanceMeasure.COSINE and q["distance_result_field"] == "distance"
    assert hits == [{"doc_id": "d1", "doc_name": "a.md", "heading": "H", "index": 0, "text": "hello", "score": 0.75}]


# ---------------------------------------------------------------- Cloud Storage
class FakeBlob:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def upload_from_string(self, data, content_type):
        self.store[self.name] = (data, content_type)

    def exists(self):
        return self.name in self.store

    def delete(self):
        del self.store[self.name]


class FakeBucket:
    def __init__(self, name):
        self.name, self.objects = name, {}

    def blob(self, name):
        return FakeBlob(self.objects, name)


def test_gcs_save_and_delete():
    bucket = FakeBucket("proj-askdocs")
    files = GcsFiles("proj-askdocs", client=NS(bucket=lambda name: bucket))
    uri = files.save("d1", "My Policy (v2).pdf", b"%PDF", "application/pdf")
    assert uri == "gs://proj-askdocs/uploads/d1/My_Policy_v2_.pdf"
    assert bucket.objects["uploads/d1/My_Policy_v2_.pdf"] == (b"%PDF", "application/pdf")
    files.delete(uri)
    assert bucket.objects == {}


def test_firestore_errors_become_friendly_store_errors():
    from google.api_core import exceptions as gexc

    from app.vectorstore import StoreError

    class BrokenCollection(FakeCollection):
        def find_nearest(self, **kw):
            raise gexc.FailedPrecondition("Missing vector index configuration. Use the gcloud command ...")

    db = FakeDB()
    db.collection = lambda name: BrokenCollection(db, name)
    with pytest.raises(StoreError, match="vector index is missing or still building"):
        FirestoreStore("p", "(default)", client=db).search([0.1], 3)
