from __future__ import annotations

from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[2]
SECRET_PATTERN = (
    r"(gh[pousr]_[A-Za-z0-9_]{36,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-(proj-)?[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|"
    r"-----BEGIN (RSA|EC|OPENSSH|DSA|PGP) PRIVATE KEY-----|"
    r"[0-9]{8,12}:[A-Za-z0-9_-]{30,})"
)
RUNTIME_ARTIFACT_PATTERN = re.compile(
    r"(^|/)\.env($|\.)|\.db$|(^|/)uploads/.*\.(jpg|jpeg|png|gif|webp|pdf)$|\.log$",
    flags=re.IGNORECASE,
)


def _git(repository: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *arguments],
        cwd=repository,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode not in {0, 1}:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(arguments)} failed")
    return result


def find_head_runtime_artifacts(repository: Path) -> list[str]:
    result = _git(repository, "ls-files")
    return sorted(
        path
        for path in result.stdout.splitlines()
        if RUNTIME_ARTIFACT_PATTERN.search(path)
        and not re.search(r"(^|/)\.env\.example$", path, flags=re.IGNORECASE)
    )


def find_historical_secrets(repository: Path) -> list[str]:
    revisions = _git(repository, "rev-list", "--all").stdout.splitlines()
    findings: set[str] = set()
    for revision in revisions:
        result = _git(repository, "grep", "-IlE", SECRET_PATTERN, revision, "--")
        findings.update(result.stdout.splitlines())
    return sorted(findings)


def main() -> int:
    artifacts = find_head_runtime_artifacts(ROOT)
    secrets = find_historical_secrets(ROOT)
    if artifacts:
        print("Tracked runtime artifacts are not allowed:")
        print("\n".join(artifacts))
    if secrets:
        print("Potential secret pattern found in reachable Git history:")
        print("\n".join(secrets))
    if artifacts or secrets:
        return 1
    print("HEAD runtime-artifact policy and reachable-history secret scan passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
