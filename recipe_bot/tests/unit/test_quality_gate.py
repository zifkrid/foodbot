from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tomllib


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_ROOT = PROJECT_ROOT.parent


def _pins(requirements: str) -> dict[str, str]:
    return {
        match.group(1).lower().replace("_", "-"): match.group(2)
        for match in re.finditer(
            r"^([A-Za-z0-9_.-]+)==([^\s;\\]+)", requirements, flags=re.MULTILINE
        )
    }


def test_quality_gate_declares_reproducible_tools_and_checks() -> None:
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    lock = (PROJECT_ROOT / "requirements.lock").read_text(encoding="utf-8")
    workflow = (REPOSITORY_ROOT / ".github/workflows/quality-gate.yml").read_text(
        encoding="utf-8"
    )

    assert pyproject["tool"]["mypy"]["plugins"] == ["pydantic.mypy"]
    assert set(pyproject["tool"]["pytest"]["ini_options"]["markers"]) >= {
        "unit: isolated unit tests",
        "integration: tests using disposable infrastructure",
        "handlers: Telegram handler boundary tests",
        "contract: external adapter contract tests",
        "ocr_tools: tests requiring Tesseract and Poppler",
    }
    assert "--hash=sha256:" in lock
    assert "--require-hashes" in workflow
    for required_check in (
        "compileall",
        "ruff check",
        "mypy",
        "pytest",
        "alembic check",
        "pip-audit",
        "docker build",
        "sbom",
        "trivy",
        "secret",
    ):
        assert required_check in workflow.lower()
    assert "python -m compileall -q app tests scripts" in workflow
    assert "python -m ruff check app tests scripts" in workflow


def test_windows_gate_checks_native_failures_and_cleans_up() -> None:
    script = PROJECT_ROOT / "scripts/quality_gate.ps1"
    assert script.is_file()
    source = script.read_text(encoding="utf-8")
    assert "$ErrorActionPreference = 'Stop'" in source
    assert "function Invoke-CheckedNative" in source
    assert "if ($LASTEXITCODE -ne 0)" in source
    assert "finally" in source
    assert "Remove-Item" in source

    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        raise AssertionError("PowerShell is required to verify the Windows quality gate")
    environment = os.environ.copy()
    environment["QUALITY_TEST_PYTHON"] = sys.executable
    command = (
        f". '{script}'; "
        "Invoke-CheckedNative -FilePath $env:QUALITY_TEST_PYTHON "
        "-ArgumentList @('-c', 'import sys; sys.exit(7)'); "
        "Write-Output 'false-green'"
    )
    result = subprocess.run(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "false-green" not in result.stdout


def test_runtime_lock_matches_full_lock_and_is_hash_installed_by_docker() -> None:
    runtime_lock = (PROJECT_ROOT / "requirements-runtime.lock").read_text(encoding="utf-8")
    full_lock = (PROJECT_ROOT / "requirements.lock").read_text(encoding="utf-8")
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    runtime_pins = _pins(runtime_lock)
    full_pins = _pins(full_lock)

    assert runtime_pins
    assert "--hash=sha256:" in runtime_lock
    assert runtime_pins == {name: full_pins[name] for name in runtime_pins}
    assert "COPY requirements-runtime.lock" in dockerfile
    assert "pip install --no-cache-dir --require-hashes -r requirements-runtime.lock" in dockerfile
    assert re.search(r"FROM python:3\.11-slim@sha256:[0-9a-f]{64}", dockerfile)


def test_ci_is_hermetic_history_aware_and_uses_immutable_trivy() -> None:
    workflow = (REPOSITORY_ROOT / ".github/workflows/quality-gate.yml").read_text(
        encoding="utf-8"
    )
    security_workflow = (
        REPOSITORY_ROOT / ".github/workflows/security-hygiene.yml"
    ).read_text(encoding="utf-8")

    assert (
        "FOODBOT_ENV_FILE: ${{ runner.temp }}/foodbot-quality/does-not-exist.env"
        in workflow
    )
    assert "python3 recipe_bot/scripts/check_repository_hygiene.py" in workflow
    assert "python3 recipe_bot/scripts/check_repository_hygiene.py" in security_workflow
    hygiene_script = (
        PROJECT_ROOT / "scripts/check_repository_hygiene.py"
    ).read_text(encoding="utf-8")
    assert '"rev-list", "--all"' in hygiene_script
    assert re.search(r"uses: aquasecurity/trivy-action@[0-9a-f]{40}", workflow)
    assert "aquasec/trivy:" not in workflow
    assert "ignore-unfixed" not in workflow
    assert "severity: HIGH,CRITICAL" in workflow


def test_migration_revisions_are_included_in_both_mypy_policies() -> None:
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    debt_config = (PROJECT_ROOT / "mypy-debt.ini").read_text(encoding="utf-8")

    assert not any(
        "migrations/versions" in pattern for pattern in pyproject["tool"]["mypy"]["exclude"]
    )
    assert "migrations/versions" not in debt_config


def test_every_test_module_lives_in_a_declared_suite() -> None:
    allowed = {"unit", "integration", "handlers", "contract"}
    test_modules = {
        path.relative_to(PROJECT_ROOT / "tests").parts[0]
        for path in (PROJECT_ROOT / "tests").glob("**/test_*.py")
    }

    assert test_modules <= allowed


def test_settings_can_disable_the_project_dotenv_for_hermetic_checks(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "BOT_TOKEN=must-not-be-read\nOWNER_TELEGRAM_USER_ID=999\n",
        encoding="utf-8",
    )
    safe_env = tmp_path / "quality.env"
    safe_env.write_text(
        "BOT_TOKEN=quality-token\nOWNER_TELEGRAM_USER_ID=1\n",
        encoding="utf-8",
    )
    environment = os.environ.copy()
    environment.pop("BOT_TOKEN", None)
    environment.pop("OWNER_TELEGRAM_USER_ID", None)
    environment["FOODBOT_ENV_FILE"] = str(safe_env)
    environment["PYTHONPATH"] = str(PROJECT_ROOT)

    result = subprocess.run(
        [sys.executable, "-c", "from app.config import settings; print(settings.bot_token)"],
        cwd=tmp_path,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.strip() == "quality-token"


def test_alembic_ignores_a_decoy_working_directory_dotenv(tmp_path: Path) -> None:
    copied_project = tmp_path / "recipe_bot"
    shutil.copytree(PROJECT_ROOT / "app", copied_project / "app")
    shutil.copy2(PROJECT_ROOT / "alembic.ini", copied_project / "alembic.ini")
    (copied_project / ".env").write_text(
        "BOT_TOKEN=must-not-be-read\n"
        "OWNER_TELEGRAM_USER_ID=999\n"
        "DATABASE_URL=not-a-database-url\n",
        encoding="utf-8",
    )
    database = tmp_path / "alembic.db"
    environment = os.environ.copy()
    environment.update(
        {
            "BOT_TOKEN": "quality-token",
            "OWNER_TELEGRAM_USER_ID": "1",
            "DATABASE_URL": f"sqlite+aiosqlite:///{database.as_posix()}",
            "FOODBOT_ENV_FILE": str(tmp_path / "guaranteed-missing.env"),
            "PYTHONPATH": str(copied_project),
        }
    )

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=copied_project,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert database.is_file()
