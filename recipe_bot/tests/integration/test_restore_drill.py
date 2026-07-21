import importlib
import importlib.util
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import sys
from types import ModuleType

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest

from app.services.backup_service import create_verified_backup


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _restore_module() -> ModuleType:
    spec = importlib.util.find_spec("scripts.restore_drill")
    assert spec is not None, "disposable restore drill is not implemented"
    return importlib.import_module("scripts.restore_drill")


def _migrated_database(path: Path, sentinel_title: str) -> str:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "app/db/migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    command.upgrade(config, "head")
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head is not None
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO families (title) VALUES (?)", (sentinel_title,))
        connection.commit()
    return head


def test_restore_drill_uses_disposable_copy_and_verifies_all_acceptance_signals(
    tmp_path: Path,
) -> None:
    restore = _restore_module()
    source = tmp_path / "source.db"
    backup = tmp_path / "verified-backup.db"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    sentinel = "task12-restore-sentinel"
    head = _migrated_database(source, sentinel)
    create_verified_backup(source, backup)

    result = restore.run_restore_drill(
        backup,
        expected_revision=head,
        sentinel_title=sentinel,
        scratch_root=scratch,
    )

    assert result.to_payload() == {
        "status": "ok",
        "backup": backup.name,
        "integrity_check": "ok",
        "foreign_key_violations": 0,
        "sentinel": "present",
        "alembic_revision": head,
    }
    assert list(scratch.iterdir()) == []
    assert source.is_file()
    assert backup.is_file()


def test_restore_drill_fails_closed_for_missing_sentinel_or_wrong_revision(
    tmp_path: Path,
) -> None:
    restore = _restore_module()
    source = tmp_path / "source.db"
    backup = tmp_path / "verified-backup.db"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    head = _migrated_database(source, "known-sentinel")
    create_verified_backup(source, backup)

    with pytest.raises(restore.RestoreDrillError, match="sentinel"):
        restore.run_restore_drill(
            backup,
            expected_revision=head,
            sentinel_title="missing-sentinel",
            scratch_root=scratch,
        )
    assert list(scratch.iterdir()) == []

    with pytest.raises(restore.RestoreDrillError, match="revision"):
        restore.run_restore_drill(
            backup,
            expected_revision="not-the-head",
            sentinel_title="known-sentinel",
            scratch_root=scratch,
        )
    assert list(scratch.iterdir()) == []


def test_self_test_cli_emits_redacted_machine_readable_evidence(tmp_path: Path) -> None:
    environment = os.environ.copy()
    environment.pop("BOT_TOKEN", None)
    environment.pop("OWNER_TELEGRAM_USER_ID", None)
    environment["FOODBOT_ENV_FILE"] = str(tmp_path / "does-not-exist.env")
    result = subprocess.run(
        [sys.executable, "-m", "scripts.restore_drill", "--self-test"],
        cwd=PROJECT_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert payload["integrity_check"] == "ok"
    assert payload["foreign_key_violations"] == 0
    assert payload["sentinel"] == "present"
    assert payload["alembic_revision"].startswith("000")
    assert "task12-sentinel-" not in result.stdout
    assert "\\" not in result.stdout
    assert ":/" not in result.stdout
