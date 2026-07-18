import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

from app.config import settings
from app.db import database
from app.db.models import Base


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Read-only structural evidence from the ignored pre-migration snapshot. These
# are the model-aligned differences from 0001_initial; no application rows were
# queried or copied into this fixture.
PREVIOUS_SNAPSHOT_DIFFERENCES_FROM_0001 = {
    "not_null_columns": {
        ("families", "created_at"),
        ("recipes", "created_at"),
        ("users", "created_at"),
    },
    "indexes": {
        "ix_categories_slug",
        "ix_ingredient_aliases_alias",
        "ix_ingredient_groups_canonical_name",
        "ix_ingredients_name",
        "ix_ingredients_normalized_name",
        "ix_ingredients_recipe_id",
        "ix_recipes_category_id",
        "ix_recipes_family_id",
        "ix_steps_recipe_id",
        "ix_users_family_id",
        "ix_users_telegram_user_id",
    },
}


def _config(database_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    sync_url = f"sqlite:///{database_path.as_posix()}"
    async_url = f"sqlite+aiosqlite:///{database_path.as_posix()}"
    monkeypatch.setattr(settings, "database_url", async_url)
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "app/db/migrations"))
    config.set_main_option("sqlalchemy.url", sync_url)
    return config


def _current_revision(config: Config) -> str | None:
    engine = create_engine(config.get_main_option("sqlalchemy.url"))
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()


def _head_revision(config: Config) -> str:
    return ScriptDirectory.from_config(config).get_current_head()


def _named_indexes(database_path: Path) -> set[str]:
    with sqlite3.connect(database_path) as connection:
        return {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'index' AND name NOT LIKE 'sqlite_autoindex_%'"
            )
        }


def _not_null_columns(database_path: Path) -> set[tuple[str, str]]:
    with sqlite3.connect(database_path) as connection:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
            if row[0] != "alembic_version"
        ]
        return {
            (table, row[1])
            for table in tables
            for row in connection.execute(f'PRAGMA table_info("{table}")')
            if row[3]
        }


def _model_index_names() -> set[str]:
    return {
        index.name
        for table in Base.metadata.sorted_tables
        for index in table.indexes
        if index.name is not None
    }


def test_fresh_database_upgrades_to_head_without_model_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "fresh.db"
    config = _config(database_path, monkeypatch)

    command.upgrade(config, "head")

    assert _current_revision(config) == _head_revision(config) == "0002_schema_alignment"
    assert _named_indexes(database_path) == _model_index_names()
    assert PREVIOUS_SNAPSHOT_DIFFERENCES_FROM_0001["not_null_columns"] <= _not_null_columns(database_path)
    command.check(config)


def test_verified_previous_snapshot_can_be_stamped_then_upgraded_without_data_loss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "previous-snapshot.db"
    backup_path = tmp_path / "previous-snapshot.verified.db"
    config = _config(database_path, monkeypatch)
    engine = create_engine(config.get_main_option("sqlalchemy.url"))
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(Base.metadata.tables["families"].insert().values(title="synthetic marker"))
    finally:
        engine.dispose()

    assert _named_indexes(database_path) == PREVIOUS_SNAPSHOT_DIFFERENCES_FROM_0001["indexes"]
    backup_module = __import__("app.services.backup_service", fromlist=["create_verified_backup"])
    backup_result = backup_module.create_verified_backup(database_path, backup_path)
    assert backup_result.integrity_check == "ok"
    assert backup_result.foreign_key_violations == 0

    database.assert_schema_matches_models(settings.database_url)
    command.stamp(config, "0001_initial")
    command.upgrade(config, "head")

    assert _current_revision(config) == "0002_schema_alignment"
    assert _named_indexes(database_path) == _model_index_names()
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM families WHERE title = ?", ("synthetic marker",)
        ).fetchone() == (1,)
    command.check(config)


def test_startup_revision_check_refuses_outdated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "outdated.db"
    config = _config(database_path, monkeypatch)
    command.upgrade(config, "0001_initial")

    with pytest.raises(database.DatabaseRevisionError, match="0001_initial.*0002_schema_alignment"):
        database.assert_database_revision(settings.database_url)


def test_startup_revision_check_accepts_head_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "current.db"
    config = _config(database_path, monkeypatch)
    command.upgrade(config, "head")

    database.assert_database_revision(settings.database_url)
