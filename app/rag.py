"""
rag.py - the RAG pipelines, now streamed and traced
===================================================
INGEST   file -> text -> chunks -> embeddings -> vector store (+ original file in storage)
ANSWER   question -> query embedding -> nearest chunks -> prompt -> LLM -> answer + citations

What changed (NEW):
  * answer_events() is a GENERATOR. It yields events as they happen:
        ("start",   {...})   immediately, before any work: gives a tiny TTFB
        ("sources", {...})   after retrieval: the passages the answer will cite
        ("token",   "...")   each chunk of answer text, as the model writes it
        ("done",    {...})   citations, token counts and all the metrics
    The streaming endpoint turns these into Server-Sent Events; the classic
    /api/ask endpoint simply collects them into one JSON response.
  * Every step runs inside trace.span(...), so the dashboard can draw a waterfall:
        request
        ├── retrieve
        │   ├── embed_query        Vertex AI embedding of the question
        │   └── vector_search      Firestore find_nearest
        ├── build_prompt
        └── llm                    the whole model call
            ├── llm.prefill        call start -> first token (prompt reading + thinking)
            └── llm.decode         first token -> last token (writing the answer)
"""

import re
import uuid

from app import config
from app.chunking import chunk_text
from app.extract import SUPPORTED, extension, extract_text
from app.llm import NOT_FOUND, build_prompt
from app.observability import RequestTrace, estimate_tokens


class RAG:
    def __init__(self, embedder, store, files, writer, log):
        self.embedder, self.store, self.files, self.writer, self.log = embedder, store, files, writer, log

    # ------------------------------------------------------------------ ingest
    def ingest(self, filename: str, data: bytes, trace: RequestTrace | None = None) -> dict:
        """Upload pipeline. Each step is a span, so slow PDFs or slow embedding show up."""
        trace = trace or RequestTrace("ingest", "internal")
        with trace.span("extract", bytes=len(data)) as a:
            text = extract_text(filename, data)
            a["chars"] = len(text)
        with trace.span("chunk") as a:
            chunks = chunk_text(text, config.CHUNK_CHARS, config.CHUNK_OVERLAP)
            a["chunks"] = len(chunks)
        texts = [self._embed_text(filename, c) for c in chunks]
        with trace.span("embed_chunks", model=self.embedder.name, n=len(texts)):
            vectors = self.embedder.embed_documents(texts)
        doc_id = uuid.uuid4().hex[:12]
        with trace.span("store_file", backend=self.files.name):
            uri = self.files.save(doc_id, filename, data, SUPPORTED[extension(filename)])
        with trace.span("index", backend=self.store.name, chunks=len(chunks)):
            self.store.add_document(
                {"id": doc_id, "name": filename, "uri": uri, "size_bytes": len(data), "chars": len(text)},
                chunks, vectors,
            )
        trace.set(doc=filename, chunks=len(chunks), chars=len(text),
                  embed_tokens_est=sum(estimate_tokens(t) for t in texts),
                  embed_billable=getattr(self.embedder, "billable", False))
        timings = {s["name"]: round(s["end_ms"] - s["start_ms"], 1) for s in trace.spans if s["end_ms"] is not None}
        return {"id": doc_id, "name": filename, "chunks": len(chunks), "chars": len(text), "uri": uri,
                "timings_ms": timings, "trace_id": trace.id}

    @staticmethod
    def _embed_text(filename: str, chunk: dict) -> str:
        # Prefixing the file and section name helps retrieval for short chunks.
        head = f"{filename}" + (f" - {chunk['heading']}" if chunk.get("heading") else "")
        return f"{head}\n{chunk['text']}"

    def delete(self, doc_id: str, trace: RequestTrace | None = None) -> dict | None:
        trace = trace or RequestTrace("delete", "internal")
        with trace.span("lookup"):
            doc = self.store.get_document(doc_id)
        if not doc:
            return None
        with trace.span("delete_chunks", backend=self.store.name) as a:
            n = self.store.delete_document(doc_id)
            a["chunks"] = n
        with trace.span("delete_file", backend=self.files.name):
            self.files.delete(doc.get("uri", ""))
        trace.set(doc=doc["name"], chunks=n)
        return {"id": doc_id, "name": doc["name"], "chunks_deleted": n}

    # ------------------------------------------------------------------ answer (streamed)
    def answer_events(self, question: str, trace: RequestTrace, top_k: int | None = None):
        """Yield ("start"|"sources"|"token"|"done", payload). See the module docstring.

        Exceptions are NOT caught here: the caller decides how to report them (an SSE
        "error" event, or an HTTP 503) and marks the trace failed.
        """
        k = top_k or config.TOP_K
        # 1. Say hello at once. This first byte travels before any slow work starts: the
        #    browser can show "searching..." and we can measure TTFB separately from TTFT.
        yield ("start", {"trace_id": trace.id, "models": self._models()})

        # 2. Retrieval: embed the question, find the nearest chunks.
        with trace.span("retrieve"):
            with trace.span("embed_query", model=self.embedder.name):
                qvec = self.embedder.embed_query(question)
            with trace.span("vector_search", backend=self.store.name, k=k) as a:
                hits = self.store.search(qvec, k)
                a["top_score"] = hits[0]["score"] if hits else None
        relevant = [h for h in hits if h["score"] >= config.MIN_SCORE]
        trace.set(k=k, hits=len(hits), relevant=len(relevant),
                  top_score=hits[0]["score"] if hits else None,
                  embed_tokens_est=estimate_tokens(question),
                  embed_billable=getattr(self.embedder, "billable", False))
        sources = [{
            "n": i, "doc_id": h["doc_id"], "doc_name": h["doc_name"], "heading": h.get("heading", ""),
            "chunk": h.get("index"), "score": h["score"], "text": h["text"],
        } for i, h in enumerate(relevant, 1)]
        below = [{"doc_name": h["doc_name"], "heading": h.get("heading", ""), "score": h["score"]}
                 for h in hits if h["score"] < config.MIN_SCORE]
        yield ("sources", {"sources": sources, "below_threshold": below,
                           "retrieval_ms": round(sum(s["end_ms"] - s["start_ms"] for s in trace.spans
                                                     if s["name"] in ("embed_query", "vector_search")), 1)})

        # 3. Generation. No relevant passage -> don't call the model at all (saves money and
        #    stops the model from answering from its own memory).
        parts: list[str] = []
        usage: dict = {}
        if not relevant:
            trace.token()
            parts.append(NOT_FOUND)
            yield ("token", NOT_FOUND)
            trace.set(llm_skipped=True, answer_status="not_found")
        else:
            with trace.span("build_prompt") as a:
                a["prompt_chars"] = len(build_prompt(question, relevant))
            llm_start = trace.now_ms()
            with trace.span("llm", model=self.writer.name):
                for kind, value in self.writer.stream(question, relevant):
                    if kind == "text":
                        trace.token()            # first call records the first_token event
                        parts.append(value)
                        yield ("token", value)   # leaves this function NOW: that is the streaming
                    elif kind == "usage":
                        usage = value
            # Prefill and decode are only known once the stream is over, so we add them after.
            if trace.token_times:
                first, last = trace.token_times[0], trace.token_times[-1]
                trace.add_span("llm.prefill", llm_start, first, parent="llm",
                               note="prompt processing + thinking, until the first token")
                trace.add_span("llm.decode", first, last, parent="llm", chunks=len(trace.token_times))
            trace.set(input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                      thinking_tokens=usage.get("thinking_tokens"), tokens_estimated=usage.get("estimated"),
                      llm_billable=getattr(self.writer, "billable", False))

        # 4. Citations: which [n] did the answer actually use?
        text = "".join(parts)
        cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 0 < int(n) <= len(relevant)})
        trace.set(cited=cited, answer_chars=len(text))
        yield ("done", {"answer": text, "cited": cited, "usage": usage})

    def _models(self) -> dict:
        return {"embeddings": self.embedder.name, "llm": self.writer.name, "store": self.store.name}

    # ------------------------------------------------------------------ answer (classic)
    def answer(self, question: str, top_k: int | None = None, trace: RequestTrace | None = None) -> dict:
        """The non-streaming answer: same pipeline, all events collected into one result.
        Its TTFB equals its E2E, which is exactly the contrast the UI toggle demonstrates."""
        trace = trace or RequestTrace("ask", "internal", question=question)
        out = {"sources": [], "below_threshold": []}
        for kind, payload in self.answer_events(question, trace, top_k):
            if kind == "sources":
                out.update(payload)
            elif kind == "done":
                done = payload
        for s in out["sources"]:
            s["cited"] = s["n"] in done["cited"]
        timings = {s["name"]: round(s["end_ms"] - s["start_ms"], 1) for s in trace.spans if s["end_ms"] is not None}
        return {"answer": done["answer"], "sources": out["sources"], "below_threshold": out["below_threshold"],
                "timings_ms": {"embed_query": timings.get("embed_query", 0.0), "search": timings.get("vector_search", 0.0),
                               "generate": timings.get("llm", 0.0)},
                "usage": done["usage"], "models": self._models(), "trace_id": trace.id}
