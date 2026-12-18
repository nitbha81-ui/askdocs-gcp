"""
embeddings.py - text -> vector
==============================
Two embedders with the same interface:

  * VertexEmbedder  gemini-embedding-001 on Vertex AI. Meaning-aware: "roll back"
                    matches "route traffic to an earlier revision".
  * HashEmbedder    offline, free, no account. Hashes words into a vector, so it
                    matches shared WORDS, not meaning. Good enough to demo and test
                    the pipeline; switch to Vertex to show real semantic search.

task_type matters for Gemini embeddings: documents are embedded as
RETRIEVAL_DOCUMENT and questions as RETRIEVAL_QUERY, which improves matching.
"""

import hashlib
import math
import re
from concurrent.futures import ThreadPoolExecutor

from app import config

STOP = set("""a an and are as at be by can do does for from has have how i if in is it its my of on or
our so that the their them then there these this to was we what when where which who why will with
you your""".split())


def normalise(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class EmbeddingError(Exception):
    pass


class HashEmbedder:
    name = "hash (offline)"
    billable = False  # NEW: used by the cost estimate in observability.py

    def __init__(self, dim: int):
        self.dim = dim

    @staticmethod
    def _stem(w: str) -> str:
        for suf in ("ing", "ed", "es", "s"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                return w[: -len(suf)]
        return w

    def _vec(self, text: str) -> list[float]:
        words = [self._stem(w) for w in re.findall(r"[a-z0-9_]+", text.lower()) if w not in STOP]
        feats = words + [a + " " + b for a, b in zip(words, words[1:])]
        v = [0.0] * self.dim
        for f in feats:
            h = int.from_bytes(hashlib.md5(f.encode()).digest()[:8], "big")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        return normalise(v)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


class VertexEmbedder:
    """gemini-embedding-001 takes one text per request, so documents are embedded
    a few at a time in parallel threads."""

    billable = True  # NEW: used by the cost estimate in observability.py

    def __init__(self, project: str, location: str, model: str, dim: int, client=None):
        if client is None:
            from google import genai

            if not project:
                raise EmbeddingError("EMBEDDINGS=vertex needs GOOGLE_CLOUD_PROJECT.")
            client = genai.Client(vertexai=True, project=project, location=location)
        self.client, self.model, self.dim = client, model, dim
        self.name = f"{model} ({dim} dims)"

    def _one(self, text: str, task: str) -> list[float]:
        from google.genai import errors, types

        try:
            resp = self.client.models.embed_content(
                model=self.model,
                contents=text,
                config=types.EmbedContentConfig(task_type=task, output_dimensionality=self.dim),
            )
        except errors.APIError as exc:
            raise EmbeddingError(f"Vertex AI embeddings failed ({exc.code}): {exc.message}") from exc
        values = list(resp.embeddings[0].values)
        # Below the full 3072 dimensions, Google recommends normalising the vector.
        return normalise(values)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        with ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda t: self._one(t, "RETRIEVAL_DOCUMENT"), texts))

    def embed_query(self, text: str) -> list[float]:
        return self._one(text, "RETRIEVAL_QUERY")


def make_embedder():
    if config.EMBEDDINGS == "vertex":
        return VertexEmbedder(config.GOOGLE_CLOUD_PROJECT, config.EMBED_LOCATION, config.EMBED_MODEL, config.EMBED_DIM)
    if config.EMBEDDINGS == "hash":
        return HashEmbedder(config.EMBED_DIM)
    raise RuntimeError(f"Unknown EMBEDDINGS={config.EMBEDDINGS!r}. Use hash or vertex.")
