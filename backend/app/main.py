import asyncio
import json
import logging
from contextlib import asynccontextmanager
from time import monotonic
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from .config import ROOT, Settings, get_settings
from .provider import Gemini
from .repository import github_url
from .store import ACTIVE, Store
from .workflow import Workflow

logger = logging.getLogger(__name__)


class TaskInput(BaseModel):
    repository: str = Field(max_length=200)
    bug: str = Field(min_length=10, max_length=2500)
    auto_push: bool = False

    @field_validator("repository")
    @classmethod
    def validate_repository(cls, value: str) -> str:
        return github_url(value)

    @field_validator("bug", mode="before")
    @classmethod
    def clean_bug(cls, value):
        return value.strip() if isinstance(value, str) else value


class Decision(BaseModel):
    decision: Literal["approved", "rejected"]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    jobs: set[asyncio.Task] = set()
    worker = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = Store(settings.data_dir)
        app.state.store.interrupt_active()
        try:
            yield
        finally:
            active_jobs = tuple(jobs)
            for job in active_jobs:
                job.cancel()
            await asyncio.gather(*active_jobs, return_exceptions=True)

    app = FastAPI(title="CodePilot", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=[settings.cors_origin],
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type", "Last-Event-ID"])

    def load_task(task_id: UUID) -> dict:
        task = app.state.store.get(str(task_id))
        if task is None:
            raise HTTPException(404, "Task not found.")
        return task

    async def execute(task_id: str, payload: TaskInput):
        async with worker:
            store = app.state.store
            if not store.start(task_id):
                return
            started = monotonic()
            try:
                workflow = Workflow(settings, Gemini(settings), lambda stage, message: store.event(task_id, stage, message))
                state = await workflow.run(task_id, payload.repository, payload.bug, auto_push=payload.auto_push)
                status = state["status"]
                result = {key: state[key] for key in (
                    "root_cause", "plan", "clarification", "patch", "modified_files", "files", "tests",
                    "attempt", "error", "tokens", "regression", "baseline_output", "push_url", "push_error",
                ) if key in state}
            except (ValueError, TimeoutError) as error:
                status, result = "failed", {"error": str(error)[:800]}
            except Exception as error:
                logger.error("Task %s failed with %s", task_id, type(error).__name__)
                status, result = "failed", {"error": "The agent could not finish. Check Gemini and local service configuration."}
            store.finish(task_id, status, result, round(monotonic() - started, 2))

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/tasks", status_code=202)
    async def start_task(payload: TaskInput):
        if not settings.gemini_api_key.get_secret_value():
            raise HTTPException(503, "Set GEMINI_API_KEY and restart the backend.")
        if payload.auto_push and not settings.github_token.get_secret_value().strip():
            raise HTTPException(503, "Set CODEPILOT_GITHUB_TOKEN and restart the backend to enable GitHub pushes.")
        if len(jobs) >= 3:
            raise HTTPException(429, "The local task queue is full.")
        task_id = app.state.store.create(payload.repository, payload.bug)
        job = asyncio.create_task(execute(task_id, payload))
        jobs.add(job)
        job.add_done_callback(jobs.discard)
        return {"id": task_id, "status": "queued"}

    @app.get("/api/tasks")
    def task_history():
        return app.state.store.history()

    @app.get("/api/tasks/{task_id}")
    def task_details(task_id: UUID):
        return load_task(task_id)

    @app.get("/api/tasks/{task_id}/events")
    async def task_events(task_id: UUID, request: Request):
        load_task(task_id)
        cursor = request.headers.get("last-event-id", "0")
        after = int(cursor) if cursor.isascii() and cursor.isdecimal() and len(cursor) <= 18 else 0

        async def stream():
            nonlocal after
            heartbeat = monotonic()
            while not await request.is_disconnected():
                status = load_task(task_id)["status"]
                events = app.state.store.events(str(task_id), after)
                for event in events:
                    after = event["id"]
                    yield f"id: {after}\ndata: {json.dumps(event)}\n\n"
                if status not in ACTIVE and len(events) < 100:
                    yield "event: done\ndata: {}\n\n"
                    return
                if monotonic() - heartbeat > 10:
                    yield ": keepalive\n\n"
                    heartbeat = monotonic()
                await asyncio.sleep(0.4)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/tasks/{task_id}/review")
    def review_task(task_id: UUID, payload: Decision):
        load_task(task_id)
        if not app.state.store.review(str(task_id), payload.decision):
            raise HTTPException(409, "This patch is no longer awaiting review.")
        return load_task(task_id)

    @app.get("/api/tasks/{task_id}/patch")
    def download_patch(task_id: UUID):
        task = load_task(task_id)
        if task["status"] not in {"approved", "pushed"}:
            raise HTTPException(409, "Approve the patch before downloading it.")
        return PlainTextResponse(task["result"]["patch"], headers={
            "Content-Disposition": f'attachment; filename="codepilot-{task_id}.patch"',
        })

    @app.get("/api/evaluation")
    def evaluation():
        results = ROOT / "evaluation" / "results.json"
        return json.loads(results.read_text(encoding="utf-8")) if results.is_file() else {"runs": []}

    return app


app = create_app()
