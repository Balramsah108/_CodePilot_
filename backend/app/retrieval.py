import ast
import re
from collections.abc import Callable
from dataclasses import dataclass
from math import ceil
from pathlib import PurePosixPath
from time import sleep
from typing import TypeVar

import chromadb
from google.genai.errors import APIError
from langchain_core.embeddings import Embeddings

from .repository import JS_SUFFIXES, MAX_FILES, SOURCE_SUFFIXES, Repository

MAX_CHUNKS = 400
CHUNK_LINES = 65
CHUNK_CHARS = 4_000
Embedding = TypeVar("Embedding", list[float], list[list[float]])


class EmbeddingQuotaError(ValueError):
    pass


def _quota_delay(error: APIError) -> int | None:
    message = (error.message or "").lower()
    if "per day" in message or "daily" in message:
        return None
    match = re.search(r"retry in (\d+(?:\.\d+)?)s", message)
    if match:
        seconds = float(match.group(1))
        return ceil(seconds) + 1 if seconds <= 60 else None
    return 60 if "per minute" in message else None


@dataclass(frozen=True)
class Chunk:
    text: str
    path: str
    symbol: str
    start: int
    end: int

    def metadata(self) -> dict:
        return {"path": self.path, "symbol": self.symbol, "start": self.start, "end": self.end}


def code_chunks(path: str, source: str) -> list[Chunk]:
    lines = source.splitlines()
    if not lines:
        return []
    if PurePosixPath(path).suffix.lower() in JS_SUFFIXES:
        declaration = re.compile(
            r"^(?:export\s+(?:default\s+)?)?(?:(?:async\s+)?function\s*\*?\s+|class\s+|"
            r"(?:const|let|var)\s+)([\w$]+)"
        )
        chunks = []
        start, symbol = 1, "<module>"
        for number, line in enumerate(lines, 1):
            if match := declaration.match(line):
                chunks.extend(_chunk_range(path, symbol, lines, start, number - 1))
                start, symbol = number, match[1]
        return chunks + _chunk_range(path, symbol, lines, start, len(lines))
    try:
        tree = ast.parse(source.removeprefix("\ufeff"))
    except SyntaxError:
        return _chunk_range(path, "<module>", lines, 1, len(lines))

    chunks = []
    cursor = 1
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = _start(node)
        chunks.extend(_chunk_range(path, "<module>", lines, cursor, start - 1))
        if isinstance(node, ast.ClassDef):
            cursor = start
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    start_method = _start(member)
                    chunks.extend(_chunk_range(path, node.name, lines, cursor, start_method - 1))
                    chunks.extend(_chunk_range(path, f"{node.name}.{member.name}", lines,
                                               start_method, member.end_lineno))
                    cursor = member.end_lineno + 1
            chunks.extend(_chunk_range(path, node.name, lines, cursor, node.end_lineno))
        else:
            chunks.extend(_chunk_range(path, node.name, lines, start, node.end_lineno))
        cursor = node.end_lineno + 1
    chunks.extend(_chunk_range(path, "<module>", lines, cursor, len(lines)))
    return chunks


def _start(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> int:
    return min([node.lineno, *(item.lineno for item in node.decorator_list)])


def _chunk_range(path: str, symbol: str, lines: list[str], start: int, end: int) -> list[Chunk]:
    chunks = []
    for first in range(start, end + 1, CHUNK_LINES):
        last = min(first + CHUNK_LINES - 1, end)
        snippet = "\n".join(lines[first - 1:last])
        if snippet.strip():
            chunks.append(Chunk(snippet[:CHUNK_CHARS], path, symbol, first, last))
    return chunks


class CodeIndex:
    def __init__(self, embeddings: Embeddings, task_id: str,
                 emit: Callable[[str, str], None] | None = None):
        self.embeddings = embeddings
        self.emit = emit
        self.client = chromadb.EphemeralClient()
        self.collection = self.client.create_collection(f"code-{task_id}", embedding_function=None)
        self.chunks: list[Chunk] = []
        self.use_embeddings = True

    def _embed(self, operation: Callable[[], Embedding], stage: str) -> Embedding:
        for attempt in range(3):
            try:
                return operation()
            except Exception as error:
                api_error = error if isinstance(error, APIError) else error.__cause__
                if not isinstance(api_error, APIError) or api_error.code != 429:
                    raise
                delay = _quota_delay(api_error)
                if delay is None or attempt == 2:
                    raise EmbeddingQuotaError(
                        "Gemini returned 429 while embedding code. Check your embedding quota in Google AI Studio."
                    ) from error
                if self.emit:
                    self.emit(stage, f"Gemini embedding limit reached. Retrying in {delay} seconds.")
                sleep(delay)

    def build(self, repo: Repository, targets: list[str] | None = None) -> int:
        self.use_embeddings = not targets
        for path in targets or repo.list_files(limit=MAX_FILES):
            if PurePosixPath(path).suffix.lower() not in SOURCE_SUFFIXES or path.endswith(".min.js"):
                continue
            try:
                chunks = code_chunks(path, repo.read_source(path))
            except (OSError, ValueError):
                continue
            self.chunks.extend(chunks[:MAX_CHUNKS - len(self.chunks)])
            if len(self.chunks) == MAX_CHUNKS:
                break
        if not self.use_embeddings:
            return len(self.chunks)
        for offset in range(0, len(self.chunks), 32):
            batch = self.chunks[offset:offset + 32]
            documents = [f"{chunk.path} {chunk.symbol}\n{chunk.text}" for chunk in batch]
            try:
                vectors = self._embed(lambda: self.embeddings.embed_documents(documents), "indexing")
            except EmbeddingQuotaError:
                self.use_keyword_search("indexing")
                break
            self.collection.add(ids=[str(i) for i in range(offset, offset + len(batch))],
                                documents=documents, metadatas=[chunk.metadata() for chunk in batch],
                                embeddings=vectors)
        return len(self.chunks)

    def use_keyword_search(self, stage: str) -> None:
        self.use_embeddings = False
        if self.emit:
            self.emit(stage, "Gemini embedding quota exhausted. Continuing with local source search.")

    def retrieve(self, query: str, limit: int = 6) -> list[dict]:
        if not self.chunks:
            return []
        tokens = set(re.findall(r"\w{3,}", query.lower()))
        relevance = dict.fromkeys(range(len(self.chunks)), 0.0)
        if self.use_embeddings:
            try:
                vector = self._embed(lambda: self.embeddings.embed_query(query), "retrieving")
            except EmbeddingQuotaError:
                self.use_keyword_search("retrieving")
            else:
                semantic = self.collection.query(query_embeddings=[vector],
                                                 n_results=min(len(self.chunks), limit * 2), include=[])["ids"][0]
                relevance.update({int(index): 1 / (rank + 2) for rank, index in enumerate(semantic)})
        for index, chunk in enumerate(self.chunks):
            identifiers = set(re.findall(r"\w{3,}", f"{chunk.path} {chunk.symbol} {chunk.text}".lower()))
            overlap = len(tokens & identifiers)
            if overlap:
                relevance[index] = relevance.get(index, 0) + min(overlap, 5) * 0.10
            if chunk.symbol.lower() in tokens:
                relevance[index] += 2
        ranked = sorted(relevance, key=lambda index: (-relevance[index], index))[:limit]
        return [{**self.chunks[index].metadata(), "text": self.chunks[index].text} for index in ranked]

    def close(self) -> None:
        self.client.delete_collection(self.collection.name)
