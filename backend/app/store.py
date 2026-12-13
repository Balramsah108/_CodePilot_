import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ACTIVE = {"queued", "running"}


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "tasks.sqlite3"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, repository TEXT NOT NULL, bug TEXT NOT NULL,
                    status TEXT NOT NULL, created_at TEXT NOT NULL, duration REAL, result TEXT
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
                    stage TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS task_events ON events(task_id, id);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, repository: str, bug: str) -> str:
        task_id = str(uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO tasks VALUES (?, ?, ?, 'queued', ?, NULL, NULL)",
                       (task_id, repository, bug, timestamp()))
            self._record(db, task_id, "queued", "Task queued.")
        return task_id

    def _record(self, db, task_id: str, stage: str, message: str) -> None:
        db.execute("INSERT INTO events (task_id, stage, message, created_at) VALUES (?, ?, ?, ?)",
                   (task_id, stage, message, timestamp()))

    def event(self, task_id: str, stage: str, message: str) -> None:
        with self.connect() as db:
            self._record(db, task_id, stage, message)

    def start(self, task_id: str) -> bool:
        with self.connect() as db:
            return db.execute("UPDATE tasks SET status='running' WHERE id=? AND status='queued'",
                              (task_id,)).rowcount == 1

    def finish(self, task_id: str, status: str, result: dict, duration: float) -> None:
        with self.connect() as db:
            changed = db.execute("UPDATE tasks SET status=?, result=?, duration=? WHERE id=? AND status='running'",
                                 (status, json.dumps(result), duration, task_id)).rowcount
            if changed:
                if status == "awaiting_review":
                    message = "Patch ready for review."
                elif status == "pushed":
                    message = "The tested patch was pushed to a new GitHub branch."
                elif status == "needs_details":
                    message = result["clarification"]
                elif status == "no_finding":
                    message = "Review completed without a confirmed functional defect."
                else:
                    message = result["error"]
                self._record(db, task_id, status, message)

    def interrupt_active(self) -> None:
        message = "CodePilot stopped before this task finished. Start a new task to rerun it."
        with self.connect() as db:
            rows = db.execute("UPDATE tasks SET status='failed', result=? "
                              "WHERE status IN ('queued', 'running') RETURNING id", (json.dumps({"error": message}),))
            for row in rows:
                self._record(db, row["id"], "failed", message)

    def get(self, task_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            return None
        task = dict(row)
        task["result"] = json.loads(task["result"]) if task["result"] else None
        return task

    def history(self) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, repository, bug, status, created_at, duration FROM tasks ORDER BY created_at DESC LIMIT 100"
            )]

    def events(self, task_id: str, after: int) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, stage, message, created_at FROM events WHERE task_id=? AND id>? ORDER BY id LIMIT 100",
                (task_id, after),
            )]

    def review(self, task_id: str, decision: str) -> bool:
        with self.connect() as db:
            changed = db.execute("UPDATE tasks SET status=? WHERE id=? AND status='awaiting_review'",
                                 (decision, task_id)).rowcount
            if changed:
                self._record(db, task_id, decision, f"Patch {decision}.")
            return changed == 1
