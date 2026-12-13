import hashlib
import re
from types import SimpleNamespace

from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage

from backend.app.workflow import Diagnosis


class LocalEmbeddings(Embeddings):
    def embed_query(self, text: str) -> list[float]:
        vector = [0.0] * 48
        for word in re.findall(r"[a-zA-Z_]+", text.lower()):
            bucket = int.from_bytes(hashlib.blake2s(word.encode(), digest_size=2).digest()) % len(vector)
            vector[bucket] += 1
        return vector

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]


class ScriptedChat:
    """Drive the real graph with deterministic model responses in verification runs."""

    def __init__(self, scenario, retry: bool):
        self.scenario = scenario
        self.retry = retry
        self.patch_calls = 0
        self.investigation_calls = 0

    def bind_tools(self, definitions):
        assert any(tool["function"]["name"] == "read_file" for tool in definitions)
        return self

    async def ainvoke(self, messages):
        self.investigation_calls += 1
        if self.investigation_calls == 1:
            return AIMessage(content="", tool_calls=[{
                "id": "fixture-read", "name": "read_file", "args": {"path": "target.py"},
            }])
        assert self.scenario.broken.strip().splitlines()[0] in messages[-1].content
        return AIMessage(content="Source inspected.")

    def with_structured_output(self, schema, include_raw=True):
        async def reply(messages):
            if schema is Diagnosis:
                parsed = schema(outcome="fix", clarification="",
                                root_cause="The current expression in target.py violates the reported behavior.",
                                plan=["Replace that expression in target.py and verify the regression test."])
            else:
                old, new = self.scenario.broken, self.scenario.fixed
                first_attempt = self.patch_calls == 0
                self.patch_calls += 1
                if self.retry:
                    intermediate = old + "  # first attempt"
                    if first_attempt:
                        new = intermediate
                    else:
                        assert "FAILED" in messages[-1].content
                        old = intermediate
                parsed = schema(edits=[{"path": "target.py", "old": old, "new": new}])
            return {"raw": AIMessage(content=""), "parsed": parsed}

        return SimpleNamespace(ainvoke=reply)


def scripted_model(scenario, retry: bool = False):
    return SimpleNamespace(chat=ScriptedChat(scenario, retry), embeddings=LocalEmbeddings())
