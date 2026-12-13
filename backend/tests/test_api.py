import asyncio
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.genai.errors import ServerError
from langchain_core.messages import AIMessage
from pydantic import SecretStr

from backend.app import main, repository, workflow
from backend.app.config import Settings
from backend.app.repository import git
from backend.app.sandbox import TestResult as RunnerResult
from evaluation.scenarios import SCENARIOS
from evaluation.scripted import scripted_model


def wait_for_review(client, task_id):
    deadline = monotonic() + 25
    while monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()
        if task["status"] not in {"queued", "running"}:
            return task
        sleep(0.1)
    pytest.fail("Task did not reach review in time.")


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_task_review(monkeypatch, tmp_path, decision):
    scenario = SCENARIOS[0]
    settings = Settings(_env_file=None, data_dir=tmp_path, gemini_api_key=SecretStr("fixture"))
    monkeypatch.setattr(main, "Gemini", lambda _settings: scripted_model(scenario, retry=True))
    monkeypatch.setattr(main, "Workflow", lambda settings, model, emit:
                        workflow.Workflow(settings, model, emit, scenario.prepare))

    def tests(repo, _settings):
        if scenario.fixed in repo.read_source("target.py"):
            return RunnerResult(status="passed", exit_code=0, output="1 passed")
        return RunnerResult(status="failed", exit_code=1, output="FAILED test_regression")

    monkeypatch.setattr(workflow, "run_tests", tests)
    with TestClient(main.create_app(settings)) as client:
        assert client.post("/api/tasks", json={"repository": "file:///tmp/a", "bug": scenario.report}).status_code == 422
        response = client.post("/api/tasks", json={"repository": "https://github.com/org/repo", "bug": scenario.report})
        assert response.status_code == 202
        task_id = response.json()["id"]
        endpoint = f"/api/tasks/{task_id}"
        task = wait_for_review(client, task_id)
        assert task["status"] == "awaiting_review", task["result"]
        assert [test["status"] for test in task["result"]["tests"]] == ["failed", "passed"]
        assert client.get(f"{endpoint}/patch").status_code == 409
        stream = client.get(f"{endpoint}/events")
        assert "event: done" in stream.text and "Preparing patch attempt 2" in stream.text
        first_id = stream.text.splitlines()[0].removeprefix("id: ")
        replay = client.get(f"{endpoint}/events", headers={"Last-Event-ID": first_id})
        assert "Task queued" not in replay.text
        assert client.post(f"{endpoint}/review", json={"decision": decision}).json()["status"] == decision
        assert client.post(f"{endpoint}/review", json={"decision": "approved"}).status_code == 409
        patch = client.get(f"{endpoint}/patch")
        if decision == "approved":
            assert patch.text == task["result"]["patch"] and patch.headers["content-disposition"].endswith('.patch"')
        else:
            assert patch.status_code == 409
        assert client.get("/api/tasks").json()[0]["id"] == task_id
    assert (tmp_path / "checkpoints.sqlite3").is_file()
    assert not list((tmp_path / "workspaces").iterdir())
    with TestClient(main.create_app(settings)) as client:
        assert client.get(endpoint).json()["status"] == decision


@pytest.mark.parametrize("push_allowed", [True, False])
def test_auto_push_publishes_verified_patch_or_keeps_review(monkeypatch, tmp_path, push_allowed):
    scenario = SCENARIOS[0]
    remote = tmp_path / "remote.git"
    remote.mkdir()
    git(remote, "init", "--bare")
    settings = Settings(_env_file=None, data_dir=tmp_path, gemini_api_key=SecretStr("fixture"),
                        github_token=SecretStr("push-fixture"))
    monkeypatch.setattr(main, "Gemini", lambda _settings: scripted_model(scenario))
    monkeypatch.setattr(main, "Workflow", lambda settings, model, emit:
                        workflow.Workflow(settings, model, emit, scenario.prepare))
    monkeypatch.setattr(workflow, "run_tests", lambda *_: RunnerResult(status="passed", exit_code=0, output="1 passed"))

    def local_transport(repo, *args, **kwargs):
        if "push" not in args:
            assert "github_token" not in kwargs
            return git(repo, *args, **kwargs)
        assert kwargs["github_token"] == "push-fixture"
        assert args[-2] == "https://github.com/org/repo.git"
        if not push_allowed:
            raise ValueError("GitHub rejected the push.")
        return git(repo, "push", args[-4], "--", str(remote), args[-1])

    monkeypatch.setattr(repository, "git", local_transport)
    with TestClient(main.create_app(settings)) as client:
        response = client.post("/api/tasks", json={
            "repository": "https://github.com/org/repo", "bug": scenario.report, "auto_push": True,
        })
        assert response.status_code == 202
        task_id = response.json()["id"]
        task = wait_for_review(client, task_id)
        endpoint = f"/api/tasks/{task_id}"
        if push_allowed:
            branch = f"codepilot/fix-{task_id}"
            assert task["status"] == "pushed", task["result"]
            assert task["result"]["push_url"] == f"https://github.com/org/repo/tree/{branch}"
            assert scenario.fixed in git(remote, "show", f"refs/heads/{branch}:target.py")
            assert client.get(f"{endpoint}/patch").status_code == 200
        else:
            assert task["status"] == "awaiting_review"
            assert task["result"]["push_error"] == "GitHub rejected the push."
            assert task["result"]["patch"]
            assert not git(remote, "for-each-ref", "refs/heads")


def test_retry_limit(monkeypatch, tmp_path):
    scenario = SCENARIOS[0]
    settings = Settings(_env_file=None, data_dir=tmp_path, max_attempts=3)
    model = scripted_model(scenario)
    monkeypatch.setattr(workflow, "run_tests", lambda *_: RunnerResult(status="failed", exit_code=1, output="FAILED"))
    runner = workflow.Workflow(settings, model, lambda *_: None, scenario.prepare)
    result = asyncio.run(runner.run("test-retry-limit", "fixture", scenario.report))
    assert result["status"] == "failed"
    assert result["attempt"] == 3
    assert [item["status"] for item in result["tests"]] == ["failed", "invalid_patch", "invalid_patch"]


@pytest.mark.parametrize("recovers", [True, False])
def test_patch_retry_after_gemini_503_preserves_earlier_results(monkeypatch, tmp_path, recovers):
    scenario = SCENARIOS[0]
    settings = Settings(_env_file=None, data_dir=tmp_path, gemini_api_key=SecretStr("fixture"))
    model = scripted_model(scenario)
    structured = model.chat.with_structured_output
    patch_requests = 0

    def respond(schema, include_raw=True):
        if schema is not workflow.PatchProposal:
            return structured(schema, include_raw)

        async def reply(_messages):
            nonlocal patch_requests
            patch_requests += 1
            if patch_requests == 2 or (patch_requests == 3 and not recovers):
                raise ServerError(503, {"error": {"message": "temporary outage", "status": "UNAVAILABLE"}})
            old = "missing snippet" if patch_requests == 1 else scenario.broken
            return {"raw": AIMessage(content=""), "parsed": schema(edits=[
                {"path": "target.py", "old": old, "new": scenario.fixed},
            ])}

        return SimpleNamespace(ainvoke=reply)

    monkeypatch.setattr(model.chat, "with_structured_output", respond)
    monkeypatch.setattr(workflow, "GEMINI_RETRY_DELAY", 0)
    monkeypatch.setattr(main, "Gemini", lambda _settings: model)
    monkeypatch.setattr(main, "Workflow", lambda settings, model, emit:
                        workflow.Workflow(settings, model, emit, scenario.prepare))
    monkeypatch.setattr(workflow, "run_tests", lambda *_: RunnerResult(status="passed", exit_code=0, output="1 passed"))

    with TestClient(main.create_app(settings)) as client:
        task_id = client.post("/api/tasks", json={
            "repository": "https://github.com/org/repo", "bug": scenario.report,
        }).json()["id"]
        task = wait_for_review(client, task_id)
        assert patch_requests == 3
        assert task["result"]["tests"][0]["status"] == "invalid_patch"
        assert "temporarily unavailable (503)" in client.get(f"/api/tasks/{task_id}/events").text
        if recovers:
            assert task["status"] == "awaiting_review", task["result"]
            assert task["result"]["tests"][-1]["status"] == "passed"
        else:
            assert task["status"] == "failed", task["result"]
            assert "Gemini remained unavailable (503)" in task["result"]["error"]
            assert task["result"]["root_cause"]


@pytest.mark.parametrize("baseline_status, expected", [("failed", "awaiting_review"), ("passed", "unverified"),
                                                       ("unavailable", "unverified")])
def test_missing_suite_requires_a_regression_that_fails_on_original(monkeypatch, tmp_path, baseline_status, expected):
    scenario = SCENARIOS[0]
    settings = Settings(_env_file=None, data_dir=tmp_path)
    runner = workflow.Workflow(settings, scripted_model(scenario), lambda *_: None, scenario.prepare)
    structured = runner.structured

    async def respond(schema, messages):
        if schema is workflow.RegressionCheck:
            return schema(source="def test_behavior(): assert 1 == 2")
        return await structured(schema, messages)

    calls = []
    def run_tests(*args, regression=None, baseline=False):
        calls.append((regression, baseline))
        if regression is None:
            return RunnerResult(status="no_tests", exit_code=5, output="no tests ran")
        if baseline:
            return RunnerResult(status=baseline_status, output="E       assert 1 == 2")
        return RunnerResult(status="passed", exit_code=0, output="1 passed")

    monkeypatch.setattr(runner, "structured", respond)
    monkeypatch.setattr(workflow, "run_tests", run_tests)
    result = asyncio.run(runner.run("test-no-tests", "fixture", scenario.report))
    assert result["status"] == expected
    assert result["attempt"] == 1
    assert result["patch"]
    assert calls[:2] == [(None, False), (result["regression"], True)]
    assert calls[2:] == ([(result["regression"], False)] if expected == "awaiting_review" else [])


def test_ambiguous_report_asks_for_details_without_building_a_patch(monkeypatch, tmp_path):
    scenario = SCENARIOS[0]
    settings = Settings(_env_file=None, data_dir=tmp_path, gemini_api_key=SecretStr("fixture"))
    model = scripted_model(scenario)
    question = "Which document file should I inspect, and what problem did you see?"

    def structured(schema, include_raw=True):
        assert schema is workflow.Diagnosis

        async def diagnosis(_messages):
            return {"raw": AIMessage(content=""), "parsed": schema(
                outcome="needs_details", root_cause="", plan=[], clarification=question,
            )}

        return SimpleNamespace(ainvoke=diagnosis)

    monkeypatch.setattr(model.chat, "with_structured_output", structured)
    monkeypatch.setattr(main, "Gemini", lambda _settings: model)
    monkeypatch.setattr(main, "Workflow", lambda settings, model, emit:
                        workflow.Workflow(settings, model, emit, scenario.prepare))
    monkeypatch.setattr(workflow, "run_tests", lambda *_: pytest.fail("No tests should run for this report."))

    with TestClient(main.create_app(settings)) as client:
        task_id = client.post("/api/tasks", json={
            "repository": "https://github.com/org/repo", "bug": "what are the major bugs in document file",
        }).json()["id"]
        task = wait_for_review(client, task_id)
        assert task["status"] == "needs_details", task["result"]
        assert task["result"]["clarification"] == question
        assert {"attempt", "patch", "tests"}.isdisjoint(task["result"])
        assert client.get("/api/tasks").json()[0]["status"] == "needs_details"
        events = client.get(f"/api/tasks/{task_id}/events").text
        assert question in events and "event: done" in events
        assert "Preparing patch attempt" not in events
        assert client.get(f"/api/tasks/{task_id}/patch").status_code == 409


def test_named_js_review_can_reach_patch_review_without_a_reported_symptom(monkeypatch, tmp_path):
    model = scripted_model(SCENARIOS[0])

    def prepare(_url, root):
        root.mkdir()
        (root / "app.js").write_text("function sum(a, b) { return a - b }\n", encoding="utf-8")
        git(root, "init")
        git(root, "add", "app.js")
        git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "JS fixture")
        git(root, "update-ref", "refs/remotes/origin/main", "HEAD")

    async def investigate(messages):
        assert "function sum(a, b)" in messages[-1].content
        return AIMessage(content="Inspected app.js.")

    monkeypatch.setattr(model.chat, "ainvoke", investigate)
    flow = workflow.Workflow(Settings(data_dir=tmp_path), model, lambda *_: None, prepare)
    outcomes = iter(["no_finding", "fix"])

    async def structured(schema, _messages):
        if schema is workflow.Diagnosis:
            return schema(outcome=next(outcomes), root_cause="app.js subtracts the second argument.",
                          plan=["Add the arguments."], clarification="")
        assert schema is workflow.PatchProposal
        return schema(edits=[{"path": "app.js", "old": "a - b", "new": "a + b"}])

    def verify(repo, _settings):
        assert repo.modified_files() == ["app.js"] and "return a + b" in repo.read_source("app.js")
        return RunnerResult(status="passed", exit_code=0, output="1 passed")

    monkeypatch.setattr(flow, "structured", structured)
    monkeypatch.setattr(workflow, "run_tests", verify)
    url = "https://github.com/org/repo"
    result = asyncio.run(flow.run("named-js-review", url, f"{url}/blob/main/app.js what are the major bugs in sum?"))
    assert result["status"] == "awaiting_review" and result["attempt"] == 1
