from pathlib import Path

import pytest

from backend.app.repository import Repository, git


@pytest.fixture
def repo(tmp_path: Path) -> Repository:
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "maths.py").write_text("def total(a, b):\n    return a - b\n", encoding="utf-8")
    (workspace / "test_maths.py").write_text("from maths import total\n\ndef test_total():\n    assert total(2, 3) == 5\n", encoding="utf-8")
    git(workspace, "init")
    git(workspace, "add", ".")
    git(workspace, "-c", "user.name=CodePilot", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Fixture")
    return Repository(workspace)
