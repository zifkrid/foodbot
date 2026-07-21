from pathlib import Path
import os
import subprocess
import sys
import tomllib


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_ROOT = PROJECT_ROOT.parent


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
