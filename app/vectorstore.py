"""
vectorstore.py - where documents and chunk vectors live
=======================================================
  * MemoryStore     a Python dict. Lost on restart; one copy per instance. Local only.
  * FirestoreStore  Firestore with native vector search (find_nearest). Serverless,
                    shared by every Cloud Run instance, free tier for small demos.

Firestore layout:
  documents/{doc_id}   name, gcs_uri, size_bytes, chunks, chars, created_at
  chunks/{auto_id}     doc_id, doc_name, index, heading, text, embedding (Vector)

find_nearest needs a vector index on chunks.embedding with the same dimension as
the embeddings (setup_gcp.sh creates it):
  gcloud firestore indexes composite create --collection-group=chunks \
    --query-scope=COLLECTION \
    --field-config field-path=embedding,vector-config='{"dimension":"768","flat":"{}"}'
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone


class StoreError(Exception):
    """The vector store failed: missing index, permissions, or Firestore not set up."""


def _friendly(exc: Exception) -> str:
    msg = str(exc)
    if "index" in msg.lower() and ("vector" in msg.lower() or "find_nearest" in msg.lower()):
        return ("Firestore vector index is missing or still building. Check: gcloud firestore indexes "
                "composite list (wait for READY), or run scripts/setup_gcp.sh. " + msg[:200])
    if "403" in msg or "permission" in msg.lower():
        return "Firestore refused the request (403). Does the service account have roles/datastore.user? " + msg[:200]
    if "does not exist" in msg.lower() or "404" in msg:
        return "Firestore database not found. Create it: gcloud firestore databases create --location=REGION. " + msg[:200]
    return "Firestore error: " + msg[:300]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryStore:
    name = "memory (offline)"

    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.chunks: list[dict] = []

    def add_document(self, meta: dict, chunks: list[dict], vectors: list[list[float]]) -> str:
        doc_id = meta.get("id") or uuid.uuid4().hex[:12]
        self.docs[doc_id] = {**meta, "id": doc_id, "chunks": len(chunks), "created_at": now()}
        for c, v in zip(chunks, vectors):
            self.chunks.append({**c, "doc_id": doc_id, "doc_name": meta["name"], "embedding": v})
        return doc_id

    def list_documents(self) -> list[dict]:
        return sorted(self.docs.values(), key=lambda d: d["created_at"], reverse=True)

    def get_document(self, doc_id: str) -> dict | None:
        return self.docs.get(doc_id)

    def find_by_name(self, name: str) -> dict | None:
        return next((d for d in self.docs.values() if d["name"] == name), None)

    def delete_document(self, doc_id: str) -> int:
        before = len(self.chunks)
        self.chunks = [c for c in self.chunks if c["doc_id"] != doc_id]
        self.docs.pop(doc_id, None)
        return before - len(self.chunks)

    def search(self, query_vec: list[float], k: int) -> list[dict]:
        def cos(a, b):
            return sum(x * y for x, y in zip(a, b)) / ((math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))) or 1)
        scored = [({k2: v for k2, v in c.items() if k2 != "embedding"}, cos(query_vec, c["embedding"])) for c in self.chunks]
        scored.sort(key=lambda x: x[1], reverse=True)
        return [{**c, "score": round(s, 4)} for c, s in scored[:k]]

    def count_chunks(self) -> int:
        return len(self.chunks)


def _guard(fn):
    """Turn Google API errors from Firestore into StoreError with a hint."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        from google.api_core import exceptions as gexc

        try:
            return fn(*args, **kwargs)
        except gexc.GoogleAPICallError as exc:
            raise StoreError(_friendly(exc)) from exc
    return wrapper


class FirestoreStore:
    def __init__(self, project: str, database: str, client=None):
        from google.cloud import firestore

        self._fs = firestore
        self.db = client or firestore.Client(project=project or None, database=database)
        self.name = f"Firestore vector search ({database})"

    @_guard
    def add_document(self, meta: dict, chunks: list[dict], vectors: list[list[float]]) -> str:
        from google.cloud.firestore_v1.vector import Vector

        doc_ref = self.db.collection("documents").document(meta.get("id") or uuid.uuid4().hex[:12])
        batch = self.db.batch()
        for c, v in zip(chunks, vectors):
            ref = self.db.collection("chunks").document()
            batch.set(ref, {**c, "doc_id": doc_ref.id, "doc_name": meta["name"], "embedding": Vector(v)})
        # the document row goes last, so a half-written upload never shows as ready
        batch.set(doc_ref, {**{k: v for k, v in meta.items() if k != "id"}, "chunks": len(chunks), "created_at": now()})
        batch.commit()  # one batch holds up to 500 writes: plenty for a 5 MB demo file
        return doc_ref.id

    @_guard
    def list_documents(self) -> list[dict]:
        q = self.db.collection("documents").order_by("created_at", direction=self._fs.Query.DESCENDING)
        return [{"id": d.id, **d.to_dict()} for d in q.stream()]

    @_guard
    def get_document(self, doc_id: str) -> dict | None:
        snap = self.db.collection("documents").document(doc_id).get()
        return {"id": snap.id, **snap.to_dict()} if snap.exists else None

    @_guard
    def find_by_name(self, name: str) -> dict | None:
        from google.cloud.firestore_v1.base_query import FieldFilter

        for d in self.db.collection("documents").where(filter=FieldFilter("name", "==", name)).limit(1).stream():
            return {"id": d.id, **d.to_dict()}
        return None

    @_guard
    def delete_document(self, doc_id: str) -> int:
        from google.cloud.firestore_v1.base_query import FieldFilter

        n = 0
        batch = self.db.batch()
        for snap in self.db.collection("chunks").where(filter=FieldFilter("doc_id", "==", doc_id)).stream():
            batch.delete(snap.reference)
            n += 1
            if n % 400 == 0:
                batch.commit()
                batch = self.db.batch()
        batch.delete(self.db.collection("documents").document(doc_id))
        batch.commit()
        return n

    @_guard
    def search(self, query_vec: list[float], k: int) -> list[dict]:
        from google.cloud.firestore_v1.base_vector_query import DistanceMeasure
        from google.cloud.firestore_v1.vector import Vector

        q = self.db.collection("chunks").find_nearest(
            vector_field="embedding",
            query_vector=Vector(query_vec),
            distance_measure=DistanceMeasure.COSINE,
            limit=k,
            distance_result_field="distance",
        )
        hits = []
        for snap in q.get():
            d = snap.to_dict()
            d.pop("embedding", None)
            distance = d.pop("distance", 1.0)
            hits.append({**d, "score": round(1 - distance, 4)})  # cosine distance -> similarity
        return hits

    @_guard
    def count_chunks(self) -> int:
        result = self.db.collection("chunks").count().get()
        return int(result[0][0].value)


def make_store():
    from app import config

    if config.VECTOR_STORE == "firestore":
        return FirestoreStore(config.GOOGLE_CLOUD_PROJECT, config.FIRESTORE_DATABASE)
    if config.VECTOR_STORE == "memory":
        return MemoryStore()
    raise RuntimeError(f"Unknown VECTOR_STORE={config.VECTOR_STORE!r}. Use memory or firestore.")
