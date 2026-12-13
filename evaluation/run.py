import argparse
import asyncio
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from time import monotonic
from uuid import uuid4

from google.genai.errors import APIError
from langchain_core.messages import HumanMessage, SystemMessage

from backend.app.config import ROOT, get_settings
from backend.app.provider import Gemini
from backend.app.repository import Repository
from backend.app.sandbox import run_tests
from backend.app.workflow import SYSTEM, PatchProposal, Workflow

from .scenarios import SCENARIOS
from .scripted import scripted_model

NAMES = {
    "scripted": "Scripted workflow verification",
    "baseline": "Gemini single attempt",
    "agent": "CodePilot with Gemini",
}


async def baseline(workflow, scenario):
    with tempfile.TemporaryDirectory(dir=workflow.settings.data_dir) as temp:
        path = Path(temp) / "repo"
        scenario.prepare("", path)
        repo = Repository(path)
        proposal = await workflow.structured(PatchProposal, [SystemMessage(content=SYSTEM), HumanMessage(content=json.dumps({
            "task": "Propose a single patch as exact snippet replacements.", "bug": scenario.report,
            "path": "target.py", "source": repo.read_source("target.py"),
        }))])
        repo.apply_patch(proposal.edits)
        result = await asyncio.to_thread(run_tests, repo, workflow.settings)
        return {"status": "awaiting_review" if result.status == "passed" else "failed", "attempt": 1,
                "tests": [result.model_dump()], "tokens": workflow.tokens or None}


async def benchmark(mode, settings, scenarios):
    cases = []
    for index, scenario in enumerate(scenarios):
        started = monotonic()
        model = scripted_model(scenario, retry=index % 2 == 1) if mode == "scripted" else Gemini(settings)
        workflow = Workflow(settings, model, lambda _stage, _message: None, scenario.prepare)
        try:
            if mode == "baseline":
                state = await baseline(workflow, scenario)
            else:
                state = await workflow.run(str(uuid4()), f"fixture:{scenario.name}", scenario.report)
        except (ValueError, SyntaxError) as error:
            state = {"status": "failed", "error": str(error)[:300], "attempt": int(mode == "baseline")}
        except APIError as error:
            state = {"status": "failed", "error": f"Gemini API returned {error.code} {error.status}.",
                     "attempt": int(mode == "baseline")}
        tests = state.get("tests", [])
        case = {
            "scenario": scenario.name, "resolved": state["status"] == "awaiting_review",
            "attempts": state.get("attempt", 0), "seconds": round(monotonic() - started, 3),
            "tokens": state.get("tokens"), "test_status": tests[-1]["status"] if tests else "not_run",
        }
        if not case["resolved"]:
            case["error"] = (tests[-1]["output"] if tests else state.get("error", ""))[-650:]
        cases.append(case)
        print(f"{mode}: {scenario.name} -> {case['test_status']} ({case['attempts']} attempts)", flush=True)
    total = len(cases)
    tokens = [item["tokens"] for item in cases if item["tokens"] is not None]
    return {"mode": mode, "name": NAMES[mode], "scenarios": total,
            "chat_model": settings.chat_model if mode != "scripted" else None,
            "recorded_at": datetime.now(UTC).isoformat(),
            "success_rate": round(100 * sum(item["resolved"] for item in cases) / total, 1),
            "test_pass_rate": round(100 * sum(item["test_status"] == "passed" for item in cases) / total, 1),
            "average_attempts": round(mean(item["attempts"] for item in cases), 2),
            "average_seconds": round(mean(item["seconds"] for item in cases), 2),
            "failed_tasks": sum(not item["resolved"] for item in cases),
            "total_tokens": sum(tokens) if tokens else None, "cases": cases}


async def run(args):
    settings = get_settings()
    if args.mode != "scripted" and not settings.gemini_api_key.get_secret_value():
        raise SystemExit("Set GEMINI_API_KEY for the live benchmark. Use --mode scripted to verify the workflow locally.")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    output = args.output
    previous = json.loads(output.read_text(encoding="utf-8"))["runs"] if output.exists() else []
    modes = ["baseline", "agent"] if args.mode == "compare" else [args.mode]
    for mode in modes:
        result = await benchmark(mode, settings, SCENARIOS[:args.limit])
        previous = [run for run in previous if run["mode"] != mode] + [result]
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"runs": previous}, indent=2) + "\n", encoding="utf-8")
    print(f"Saved results to {output}")
    return int(any(run["failed_tasks"] for run in previous if run["mode"] == "scripted" and "scripted" in modes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Measure CodePilot on reproducible Python bug fixtures.")
    parser.add_argument("--mode", choices=["scripted", "baseline", "agent", "compare"], default="compare")
    parser.add_argument("--limit", type=int, choices=range(1, len(SCENARIOS) + 1), default=len(SCENARIOS))
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation" / "results.json")
    raise SystemExit(asyncio.run(run(parser.parse_args())))
