from uuid import uuid4

import pytest
from google.genai.errors import ClientError
from langchain_core.embeddings import Embeddings

from backend.app import retrieval
from backend.app.repository import git
from backend.app.retrieval import CodeIndex, code_chunks


class LocalEmbeddings(Embeddings):
    def embed_query(self, text):
        return [float("total" in text), float("assert" in text), 1.0]

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


def test_chunk_metadata():
    chunks = code_chunks("a.py", "class Example:\n    @property\n    def value(self):\n        return 1\n")
    assert [(item.symbol, item.start, item.end) for item in chunks] == [("Example", 1, 1), ("Example.value", 2, 4)]
    assert code_chunks("broken.py", "def )")[0].symbol == "<module>"


def test_retrieval(repo):
    index = CodeIndex(LocalEmbeddings(), str(uuid4()))
    try:
        assert index.build(repo) >= 2
        result = index.retrieve("total return", limit=1)[0]
        assert (result["path"], result["symbol"], result["start"]) == ("maths.py", "total", 1)
    finally:
        index.close()


def test_named_js_function_is_retrieved_directly(repo, monkeypatch):
    (repo.root / "index.js").write_text("const other = 1\nasync function runModel(input) {\n  return input\n}\n",
                                        encoding="utf-8")
    git(repo.root, "add", "index.js")
    embeddings = LocalEmbeddings()
    monkeypatch.setattr(embeddings, "embed_documents", lambda _: pytest.fail("Named files can be read directly."))
    monkeypatch.setattr(embeddings, "embed_query", lambda _: pytest.fail("No remote lookup needed."))
    index = CodeIndex(embeddings, str(uuid4()))
    try:
        assert index.build(repo, ["index.js"]) == 2
        result = index.retrieve("what are the major bugs in runModel function", 1)[0]
        assert (result["path"], result["symbol"], result["start"]) == ("index.js", "runModel", 2)
        assert "return input" in result["text"]
    finally:
        index.close()


def test_index_retries_only_the_batch_that_hit_the_minute_limit(repo, monkeypatch):
    (repo.root / "maths.py").write_text("\n".join(f"def f{i}(): return {i}" for i in range(33)), encoding="utf-8")
    embeddings = LocalEmbeddings()
    embed_documents = embeddings.embed_documents
    batch_sizes = []
    waits = []
    events = []

    def rate_limited(texts):
        batch_sizes.append(len(texts))
        if len(batch_sizes) == 2:
            error = ClientError(429, {"error": {"message": "Per minute limit. Please retry in 0.6s."}})
            raise RuntimeError("Embedding failed") from error
        return embed_documents(texts)

    monkeypatch.setattr(embeddings, "embed_documents", rate_limited)
    monkeypatch.setattr(retrieval, "sleep", waits.append)
    index = CodeIndex(embeddings, str(uuid4()), lambda stage, message: events.append((stage, message)))
    try:
        count = index.build(repo)
        assert index.collection.count() == count
        assert batch_sizes == [32, count - 32, count - 32]
        assert waits == [2]
        assert events == [("indexing", "Gemini embedding limit reached. Retrying in 2 seconds.")]
    finally:
        index.close()


def test_daily_quota_uses_local_search_without_waiting(repo, monkeypatch):
    embeddings = LocalEmbeddings()

    def daily_limit(_texts):
        raise ClientError(429, {"error": {"message": "Daily quota exceeded. Please retry in 3s."}})

    monkeypatch.setattr(embeddings, "embed_documents", daily_limit)
    monkeypatch.setattr(retrieval, "sleep", lambda _: pytest.fail("Daily limits should not be retried."))
    events = []
    index = CodeIndex(embeddings, str(uuid4()), lambda stage, message: events.append((stage, message)))
    try:
        assert index.build(repo) > 0
        assert index.retrieve("total", limit=1)[0]["symbol"] == "total"
        assert "local source search" in events[-1][1]
    finally:
        index.close()
