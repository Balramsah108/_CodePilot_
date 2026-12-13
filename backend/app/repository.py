import ast
import base64
import os
import re
import subprocess
from difflib import get_close_matches
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote

from git import Git
from pydantic import BaseModel, Field

GITHUB_URL = re.compile(r"https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9_.-]{1,100})/?")
IGNORED = {".git", ".venv", "venv", "__pycache__", "node_modules", "build", "dist", "site-packages"}
JS_SUFFIXES = {".js", ".cjs", ".mjs"}
SOURCE_SUFFIXES = {".py", *JS_SUFFIXES}
TEXT_SUFFIXES = SOURCE_SUFFIXES | {".md", ".txt", ".toml", ".cfg", ".ini", ".json", ".yml", ".yaml"}
MAX_FILE_BYTES = 256_000
MAX_REPO_BYTES = 50_000_000
MAX_FILES = 5_000


def github_url(value: str) -> str:
    match = GITHUB_URL.fullmatch(value.strip())
    if not match:
        raise ValueError("Enter a public GitHub repository as https://github.com/owner/repo.")
    owner, name = match.groups()
    name = name.removesuffix(".git")
    if name in {"", ".", ".."}:
        raise ValueError("The GitHub repository name is invalid.")
    return f"https://github.com/{owner}/{name}.git"


def git(repo: Path, *args: str, timeout: int = 15, github_token: str = "") -> str:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.pop("CODEPILOT_GITHUB_TOKEN", None)
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_LFS_SKIP_SMUDGE="1")
    if github_token:
        credentials = base64.b64encode(f"x-access-token:{github_token}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraHeader",
                   GIT_CONFIG_VALUE_0=f"Authorization: Basic {credentials}")
    result = subprocess.run(
        [Git.GIT_PYTHON_GIT_EXECUTABLE, "-c", "core.autocrlf=false", "-c", "http.followRedirects=false",
         "-c", "credential.helper=", "-c", f"core.hooksPath={os.devnull}", *args],
        cwd=repo, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
    )
    if result.returncode:
        stderr = result.stderr.decode("utf-8", errors="replace")
        if github_token:
            detail = stderr.casefold()
            if "returned error: 403" in detail or "write access to repository not granted" in detail:
                raise ValueError(
                    "GitHub denied the push (403). Check that the token includes this repository "
                    "and grants Contents: Read and write."
                )
            if "returned error: 401" in detail or "authentication failed" in detail:
                raise ValueError("GitHub rejected the token. Check that it is valid and has not expired.")
            raise ValueError("GitHub rejected the push or the connection failed. Check token access and branch rules.")
        raise ValueError(stderr.strip()[-800:]
                         or "Git could not complete the operation.")
    return result.stdout.decode("utf-8", errors="replace")


def clone_repository(url: str, destination: Path) -> None:
    url = github_url(url)
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    git(destination.parent, "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
        "clone", "--depth=1", "--no-tags", "--no-checkout", "--", url, str(destination), timeout=45)
    tree = git(destination, "ls-tree", "-r", "-l", "-z", "HEAD").strip("\0").split("\0")
    size = 0
    if len(tree) > MAX_FILES or not tree[0]:
        raise ValueError("The repository is empty or exceeds the file limit.")
    for entry in tree:
        metadata, name = entry.split("\t", 1)
        mode, kind, _, length = metadata.split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError("Repositories with symbolic links or submodules are unsupported.")
        if not path_parts(name):
            raise ValueError("The repository contains an unsupported path.")
        size += int(length)
    packed_size = sum(path.stat().st_size for path in (destination / ".git").rglob("*") if path.is_file())
    if max(size, packed_size) > MAX_REPO_BYTES:
        raise ValueError("The repository exceeds the size limit.")
    git(destination, "checkout", "--detach", "HEAD")


def path_parts(name: str) -> tuple[str, ...]:
    parts = tuple(name.split("/"))
    if any(part in {"", ".", ".."} or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
           for part in parts):
        return ()
    if any(char in name for char in ('\\', ':', '<', '>', '"', '|', '?', '*')) or any(ord(char) < 32 for char in name):
        return ()
    return parts


def supported_file(name: str) -> bool:
    parts = path_parts(name)
    return bool(parts) and not any(part.startswith(".") or part.lower() in IGNORED for part in parts) and (
        PurePosixPath(name).suffix.lower() in TEXT_SUFFIXES
    )


def editable_source(name: str, source: str) -> bool:
    path = PurePosixPath(name.lower())
    if path.suffix not in SOURCE_SUFFIXES or not supported_file(name):
        return False
    if (
        {"test", "tests", "__tests__", "spec", "specs"}.intersection(path.parts[:-1])
        or path.name == "conftest.py" or path.stem.endswith((".config", ".min"))
    ):
        return False
    test_name = (path.name.startswith(("test_", "test-")) or path.stem in {"test", "spec"}
                 or path.stem.endswith(("_test", ".test", ".spec")))
    if not test_name:
        return True
    if path.suffix != ".py":
        return False
    try:
        tree = ast.parse(source.removeprefix("\ufeff"))
    except (SyntaxError, ValueError):
        return False
    # A Python demo can use a test-like name without containing a test suite.
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
            node.name.startswith("test") or node.name == "load_tests"
        ):
            return False
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            return False
        if isinstance(node, ast.Name) and node.id in {"pytestmark", "pytest_plugins"}:
            return False
        if isinstance(node, ast.Assert):
            return False
        if isinstance(node, ast.ImportFrom) and (
            (node.module or "").split(".")[0] in {"pytest", "unittest", "nose", "nose2"}
            or any(alias.name == "*" or alias.name.startswith(("test", "Test")) for alias in node.names)
        ):
            return False
        if isinstance(node, ast.Import) and any(
            alias.name.split(".")[0] in {"pytest", "unittest", "nose", "nose2"} for alias in node.names
        ):
            return False
    return True


class Edit(BaseModel):
    path: str = Field(min_length=1, max_length=260)
    old: str = Field(min_length=1, max_length=30_000)
    new: str = Field(max_length=30_000)


class Repository:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)

    def _file(self, name: str) -> Path:
        if not supported_file(name):
            raise ValueError("The requested file path is unsupported.")
        path = self.root / name
        if path.resolve() != path or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("The requested file is unavailable, linked, or too large.")
        return path

    def list_files(self, prefix: str = "", limit: int = 120) -> list[str]:
        if prefix and not path_parts(prefix.removesuffix("/")):
            raise ValueError("Invalid repository prefix.")
        prefix = prefix.removesuffix("/")
        tracked = git(self.root, "ls-files", "-z").split("\0")
        return [name for name in tracked if supported_file(name)
                and (not prefix or name == prefix or name.startswith(prefix + "/"))][:limit]

    def report_targets(self, report: str, url: str) -> tuple[list[str], str]:
        """Resolve GitHub blob links against this checkout, including refs containing slashes."""
        files = self.list_files(limit=MAX_FILES)
        targets = []
        links = re.findall(r"https://github\.com/([^/\s]+)/([^/\s]+)/blob/([^\s?#<>`]+)", report)
        for owner, project, tail in links:
            if f"https://github.com/{owner}/{project}".casefold() != url.removesuffix(".git").rstrip("/").casefold():
                return [], "The file link points to a different repository. Use the repository that contains the file."
            tail = unquote(tail.rstrip(").,"))
            refs = git(self.root, "for-each-ref", "--points-at=HEAD", "--format=%(refname:strip=3)",
                       "refs/remotes/origin").splitlines()
            commit = git(self.root, "rev-parse", "HEAD").strip()
            revision = tail.partition("/")[0]
            if re.fullmatch(r"[0-9a-f]{7,40}", revision) and commit.startswith(revision):
                refs.append(revision)
            ref = next((ref for ref in sorted(set(refs), key=len, reverse=True) if tail.startswith(ref + "/")), None)
            if not ref:
                return [], "The file link uses a different revision. Link to the file on the repository’s current default branch."
            name = tail[len(ref) + 1:]
            if PurePosixPath(name).suffix.lower() not in SOURCE_SUFFIXES:
                return [], f"CodePilot can repair Python and JavaScript files. The linked path is {name}."
            if name not in files:
                return [], f"The linked file {name} is unavailable in this checkout. Check the path and revision."
            targets.append(name)
        if not links:
            targets = [path for path in files if path in report and PurePosixPath(path).suffix.lower() in SOURCE_SUFFIXES
                       and re.search(r"(?<![\w./-])" + re.escape(path) + r"(?![\w/-])", report)]
        return list(dict.fromkeys(targets)), ""

    def read_file(self, path: str, start: int = 1, end: int = 200) -> str:
        if end < start or end - start >= 200:
            raise ValueError("Select at most 200 lines in ascending order.")
        lines = self.read_source(path).splitlines()
        return "\n".join(f"{number}: {line}" for number, line in
                         enumerate(lines[start - 1:end], start))[:20_000]

    def read_source(self, name: str) -> str:
        content = self._file(name).read_bytes().decode("utf-8")
        if "\0" in content:
            raise ValueError("Binary files are unsupported.")
        return content

    def search_code(self, query: str, limit: int = 20) -> list[dict]:
        matches = []
        for path in self.list_files(limit=MAX_FILES):
            try:
                lines = self.read_source(path).splitlines()
            except (UnicodeError, ValueError, OSError):
                continue
            for number, line in enumerate(lines, 1):
                if query.casefold() in line.casefold():
                    matches.append({"path": path, "line": number, "text": line[:300]})
                    if len(matches) == limit:
                        return matches
        return matches

    def apply_patch(self, edits: list[Edit]) -> list[str]:
        originals: dict[Path, str] = {}
        updated: dict[Path, str] = {}
        tracked = set(self.list_files(limit=MAX_FILES))
        for edit in edits:
            if edit.path not in tracked or PurePosixPath(edit.path).suffix.lower() not in SOURCE_SUFFIXES:
                raise ValueError("Edits must target existing Python or JavaScript application files.")
            path = self._file(edit.path)
            if path not in originals:
                originals[path] = self.read_source(edit.path)
                if not editable_source(edit.path, originals[path]):
                    raise ValueError(f"CodePilot protects repository tests and configuration from edits: {edit.path}.")
            source = updated.get(path, originals[path])
            old = edit.old.replace("\r\n", "\n")
            new = edit.new.replace("\r\n", "\n")
            if "\r\n" in source:
                old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
            count = source.count(old)
            if old == new:
                raise ValueError(f"The proposed edit to {edit.path} leaves the source unchanged.")
            if count != 1:
                message = f"The edit must replace a unique, exact snippet in {edit.path}. Found {count} matches."
                lines = source.splitlines()
                anchor = next((line for line in old.splitlines() if line.strip()), "")
                nearest = get_close_matches(anchor, lines, n=1, cutoff=0.65) if anchor else []
                if nearest:
                    pos = lines.index(nearest[0])
                    excerpt = "\n".join(lines[max(0, pos - 2):pos + 7])[:650]
                    message += f" Current source near line {pos + 1}:\n{excerpt}"
                raise ValueError(message)
            updated[path] = source.replace(old, new, 1)
        for path, source in updated.items():
            if len(source.encode()) > MAX_FILE_BYTES:
                raise ValueError(f"The edited file {path.name} exceeds the size limit.")
            if path.suffix.lower() == ".py":
                ast.parse(source.removeprefix("\ufeff"), filename=path.name)
                if not editable_source(path.relative_to(self.root).as_posix(), source):
                    raise ValueError(f"The edit would turn {path.name} into a test or test configuration file.")
        written = []
        try:
            for path, source in updated.items():
                written.append(path)
                path.write_bytes(source.encode())
        except OSError:
            for path in written:
                path.write_bytes(originals[path].encode())
            raise
        return [path.relative_to(self.root).as_posix() for path in updated]

    def get_git_diff(self) -> str:
        return git(self.root, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "HEAD", "--")

    def modified_files(self) -> list[str]:
        return [name for name in git(self.root, "diff", "--name-only", "-z", "HEAD", "--").split("\0") if name]

    def push_fix(self, url: str, branch: str, patch: str, token: str) -> str:
        remote = github_url(url)
        if not patch or self.get_git_diff() != patch:
            raise ValueError("The checkout no longer matches the tested patch.")
        git(self.root, "add", "--update")
        if git(self.root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-color", "HEAD", "--") != patch:
            raise ValueError("The staged changes differ from the tested patch.")
        git(self.root, "-c", "user.name=CodePilot", "-c", "user.email=codepilot@users.noreply.github.com",
            "-c", "commit.gpgsign=false", "commit", "-m", "Fix bug with CodePilot")
        ref = f"refs/heads/{branch}"
        git(self.root, "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "push",
            f"--force-with-lease={ref}:", "--", remote, f"HEAD:{ref}", timeout=45, github_token=token)
        return f"{remote.removesuffix('.git')}/tree/{branch}"
