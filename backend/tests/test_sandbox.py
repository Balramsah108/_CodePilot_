from subprocess import CalledProcessError
from pathlib import Path

from backend.app import sandbox
from backend.app.config import Settings
from backend.app.sandbox import sandbox_command


def test_sandbox_command():
    command = sandbox_command(Path.cwd(), "test", "local-image")
    assert {"--network=none", "--read-only", "--user=65534:65534", "--cap-drop=ALL", "--pull=never"} <= set(command)
    assert [argument for argument in command if argument.startswith("type=bind,")] == [
        f"type=bind,source={Path.cwd()},target=/workspace,readonly",
    ]
    assert command[-6:] == ["-m", "pytest", "-p", "no:cacheprovider", "-q", "--basetemp=/tmp/pytest"]


def test_docker_engine_unavailable_is_not_a_test_failure(repo, monkeypatch):
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")

    def offline(command, **_kwargs):
        assert command[:2] == ["docker", "version"]
        raise CalledProcessError(1, command)

    monkeypatch.setattr(sandbox.subprocess, "run", offline)
    result = sandbox.run_tests(repo, Settings(_env_file=None))
    assert result.status == "unavailable"
    assert result.exit_code is None
    assert "Start Docker" in result.output
