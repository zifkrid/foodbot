from pathlib import Path
import subprocess

from scripts.check_repository_hygiene import (
    find_head_runtime_artifacts,
    find_historical_secrets,
)


def _git(repository: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", *arguments],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )


def _repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repository"
    repository.mkdir()
    _git(repository, "init", "--quiet")
    _git(repository, "config", "user.name", "Quality Gate")
    _git(repository, "config", "user.email", "quality@example.invalid")
    return repository


def test_history_scan_finds_a_secret_removed_from_head(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    credential = repository / "removed.txt"
    credential.write_text("sk-" + ("A" * 24), encoding="utf-8")
    _git(repository, "add", "removed.txt")
    _git(repository, "commit", "--quiet", "-m", "add credential")
    credential.unlink()
    _git(repository, "add", "--all")
    _git(repository, "commit", "--quiet", "-m", "remove credential")

    assert find_head_runtime_artifacts(repository) == []
    findings = find_historical_secrets(repository)
    assert len(findings) == 1
    assert findings[0].endswith(":removed.txt")


def test_head_artifact_policy_is_independent_of_history_scan(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    (repository / ".env").write_text("SAFE_NAME=value\n", encoding="utf-8")
    _git(repository, "add", "-f", ".env")
    _git(repository, "commit", "--quiet", "-m", "track runtime artifact")

    assert find_head_runtime_artifacts(repository) == [".env"]
