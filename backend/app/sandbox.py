import re
import shutil
import subprocess
import tempfile
from collections import deque
from pathlib import Path
from threading import Thread
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

from .config import Settings
from .repository import IGNORED, JS_SUFFIXES, MAX_FILES, Repository, git, path_parts


class TestResult(BaseModel):
    status: Literal["passed", "failed", "timed_out", "unavailable", "invalid_patch", "no_tests"]
    exit_code: int | None = None
    output: str


def sandbox_command(source: Path, name: str, image: str, *, js_files: list[str] | None = None,
                    check_file: str | None = None) -> list[str]:
    command = [
        "docker", "run", "--rm", "--name", name, "--pull=never", "--network=none", "--read-only", "--log-driver=none",
        "--user=65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--init",
        "--cpus=1", "--memory=512m", "--memory-swap=512m", "--pids-limit=64",
        "--tmpfs", "/tmp:size=64m,mode=1777", "--mount", f"type=bind,source={source},target=/workspace,readonly",
        "--workdir=/workspace", "--env=HOME=/tmp",
    ]
    if js_files:
        # Check every edited module even when the selected tests do not import it.
        driver = """
const { spawnSync } = require('node:child_process')
const [testFile, ...sources] = process.argv.slice(1)
for (const args of [...sources.map(path => ['--check', './' + path]),
                    ['--test', '--test-reporter=tap', ...(testFile ? ['./' + testFile] : [])]]) {
    const run = spawnSync(process.execPath, args, { stdio: 'inherit' })
    if (run.status !== 0) process.exit(run.status ?? 1)
}
"""
        return command + ["--entrypoint=node", image, "-e", driver, "--", check_file or "", *js_files]
    return command + ["--env=PYTEST_DISABLE_PLUGIN_AUTOLOAD=1", "--env=PYTHONPATH=/workspace:/workspace/src",
                      "--entrypoint=python", image, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q",
                      "--basetemp=/tmp/pytest", *([check_file] if check_file else [])]


def run_tests(repo: Repository, settings: Settings, *, regression: str | None = None,
              baseline: bool = False) -> TestResult:
    if not shutil.which("docker"):
        return TestResult(status="unavailable", output="The Docker CLI is unavailable.")
    try:
        subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], check=True, timeout=6,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return TestResult(status="unavailable", output="The Docker engine is unavailable. Start Docker and try again.")
    name = f"codepilot-{uuid4().hex}"
    modified = repo.modified_files()
    js_files = [path for path in modified if Path(path).suffix.lower() in JS_SUFFIXES]
    image = settings.node_test_image if js_files else settings.test_image
    runner = "Node" if js_files else "pytest"
    check_file = None
    with tempfile.TemporaryDirectory(prefix="runner-", dir=repo.root.parent, ignore_cleanup_errors=True) as temp:
        source = Path(temp).resolve()
        source.chmod(0o755)
        for path in git(repo.root, "ls-files", "-z").split("\0")[:MAX_FILES]:
            parts = path_parts(path)
            if not parts or any(part.startswith(".") or part.lower() in IGNORED for part in parts):
                continue
            original = repo.root / path
            if original.resolve() != original or not original.is_file():
                continue
            target = source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if baseline and path in modified:
                target.write_bytes(git(repo.root, "show", f"HEAD:{path}").encode("utf-8"))
            else:
                shutil.copyfile(original, target)
        if regression is not None:
            check_file = "codepilot_regression.test.cjs" if js_files else "test_codepilot_regression.py"
            if (source / check_file).exists():
                return TestResult(status="unavailable", output="The regression check filename is already in use.")
            (source / check_file).write_text(regression, encoding="utf-8")
        output_chunks: deque[bytes] = deque(maxlen=4)
        try:
            command = sandbox_command(source, name, image, js_files=js_files, check_file=check_file)
            process = subprocess.Popen(command,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        except OSError:
            return TestResult(status="unavailable", output="Docker could not start the test runner.")

        def capture_output() -> None:
            with process.stdout as stream:
                while chunk := stream.read(4096):
                    output_chunks.append(chunk)

        reader = Thread(target=capture_output, daemon=True)
        reader.start()
        try:
            code = process.wait(timeout=settings.test_timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            try:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                pass
            return TestResult(status="timed_out", output=f"{runner} exceeded the container timeout.")
        finally:
            reader.join()
        output = b"".join(output_chunks).decode("utf-8", errors="replace")
    if code == 0:
        if js_files and not re.search(r"^# pass [1-9]\d*\s*$", output, re.MULTILINE):
            return TestResult(status="no_tests", exit_code=0, output=f"Node ran no passing tests.\n{output}")
        if regression and not js_files and not re.search(r"\b[1-9]\d* passed\b", output):
            return TestResult(status="no_tests", exit_code=0, output=f"No passing regression assertion was reported.\n{output}")
        return TestResult(status="passed", exit_code=code, output=output)
    if code == 5 and not js_files:
        return TestResult(status="no_tests", exit_code=code, output=f"pytest collected no tests.\n{output}")
    if code in {1, 2}:
        return TestResult(status="failed", exit_code=code, output=output)
    return TestResult(status="unavailable", exit_code=code, output=f"Docker could not run {image}.\n{output}")
