import os
from pathlib import Path


def test_container_runs_migrations_before_bot() -> None:
    script = Path("scripts/start.sh").read_text(encoding="utf-8")

    assert script.index("alembic upgrade head") < script.index("python -m app.main")
    assert "exec python -m app.main" in script


def test_preflight_checks_external_dependencies_with_timeouts() -> None:
    script = Path("scripts/preflight.sh").read_text(encoding="utf-8")

    assert script.index("api.telegram.org") < script.index("pg_isready")
    assert "getMe" in script
    assert "--connect-timeout" in script
    assert "s3api head-bucket" in script
    assert "OPENAI_BASE_URL" in script


def test_state_backup_uses_explicit_file_bucket_and_cloudru_endpoint() -> None:
    script = Path("scripts/backup-terraform-state.sh").read_text(encoding="utf-8")

    assert "STATE_FILE" in script
    assert "BACKUP_BUCKET" in script
    assert "https://s3.cloud.ru" in script
    assert "terraform.tfstate" in script


def test_healthcheck_accepts_live_process_and_marker(tmp_path: Path) -> None:
    from app.healthcheck import is_healthy

    marker = tmp_path / "ready"
    marker.touch()

    assert is_healthy(marker=marker, pid=os.getpid()) is True
    assert is_healthy(marker=tmp_path / "missing", pid=os.getpid()) is False


def test_compose_wires_startup_healthcheck_and_ephemeral_uploads() -> None:
    compose = Path("docker-compose.yml").read_text(encoding="utf-8")

    assert "/app/scripts/start.sh" in compose
    assert "python" in compose and "app.healthcheck" in compose
    assert "/app/uploads" in compose and "tmpfs" in compose
