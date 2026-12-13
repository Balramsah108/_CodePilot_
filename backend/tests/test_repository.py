import pytest

from backend.app import repository
from backend.app.repository import Edit, git, github_url


def test_github_url():
    assert github_url("https://github.com/org/project/") == "https://github.com/org/project.git"
    for invalid in ("https://github.com.evil/org/repo", "https://x@github.com/org/repo", "https://github.com/org/.."):
        with pytest.raises(ValueError):
            github_url(invalid)


def test_github_push_reports_denied_token_access(repo, monkeypatch):
    def denied(command, **_kwargs):
        return repository.subprocess.CompletedProcess(
            command, 128, stderr=b"fatal: The requested URL returned error: 403\n"
        )

    monkeypatch.setattr(repository.subprocess, "run", denied)
    with pytest.raises(ValueError, match=r"denied the push \(403\).*Contents: Read and write"):
        git(repo.root, "push", github_token="fixture")


def test_read_and_patch(repo):
    assert repo.list_files() == ["maths.py", "test_maths.py"]
    assert repo.search_code("return")[0]["line"] == 2
    with pytest.raises(ValueError):
        repo.read_file("../maths.py")
    with pytest.raises(ValueError):
        repo.apply_patch([Edit(path="test_maths.py", old="== 5", new="== -1")])
    with pytest.raises(SyntaxError):
        repo.apply_patch([Edit(path="maths.py", old="return a - b", new="return )")])
    assert not repo.get_git_diff()
    assert repo.apply_patch([Edit(path="maths.py", old="a - b", new="a + b")]) == ["maths.py"]
    assert "+    return a + b" in repo.get_git_diff()


def test_python_demo_with_test_suffix_can_be_patched(repo):
    name = "incorrect_test.py"
    (repo.root / name).write_text("def total(a, b):\n    return a - b\n", encoding="utf-8")
    git(repo.root, "add", name)
    assert repo.apply_patch([Edit(path=name, old="a - b", new="a + b")]) == [name]
    assert "a + b" in repo.read_source(name)
    with pytest.raises(ValueError, match="test or test configuration"):
        repo.apply_patch([Edit(path=name, old="return a + b", new="return a + b\n\ndef test_total(): pass")])


def test_javascript_link_targets_the_tracked_file_at_this_revision(repo):
    for path in ("index.js", "index.test.js"):
        (repo.root / path).write_text("function total(a, b) { return a - b }", encoding="utf-8")
    git(repo.root, "add", ".")
    git(repo.root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "JS fixture")
    git(repo.root, "update-ref", "refs/remotes/origin/main", "HEAD")
    base = "https://github.com/example/demo"
    targets, error = repo.report_targets(f"{base}/blob/main/index.js#L1 review total", base + ".git")
    assert targets == ["index.js"] and not error
    assert repo.report_targets(f"{base}/blob/other/index.js", base)[1]
    assert repo.report_targets(f"{base}/blob/main/missing.js", base)[1]
    assert repo.report_targets(f"{base}/blob/main/index.js", base + "2")[1]
    assert repo.report_targets("review total in index.js", base) == (["index.js"], "")
    assert repo.apply_patch([Edit(path="index.js", old="a - b", new="a + b")]) == ["index.js"]
    with pytest.raises(ValueError):
        repo.apply_patch([Edit(path="index.test.js", old="a - b", new="a + b")])
