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

PREVIOUS_SNAPSHOT_DDL = """
CREATE TABLE families (
    id INTEGER NOT NULL PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE (title)
);
CREATE TABLE categories (
    id INTEGER NOT NULL PRIMARY KEY,
    slug VARCHAR(64) NOT NULL,
    title VARCHAR(64) NOT NULL,
    hashtag VARCHAR(64) NOT NULL,
    UNIQUE (hashtag)
);
CREATE UNIQUE INDEX ix_categories_slug ON categories (slug);
CREATE TABLE ingredient_groups (
    id INTEGER NOT NULL PRIMARY KEY,
    canonical_name VARCHAR(255) NOT NULL
);
CREATE UNIQUE INDEX ix_ingredient_groups_canonical_name
    ON ingredient_groups (canonical_name);
CREATE TABLE users (
    id INTEGER NOT NULL PRIMARY KEY,
    telegram_user_id INTEGER NOT NULL,
    full_name VARCHAR(255),
    family_id INTEGER NOT NULL REFERENCES families (id),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE UNIQUE INDEX ix_users_telegram_user_id ON users (telegram_user_id);
CREATE INDEX ix_users_family_id ON users (family_id);
CREATE TABLE recipes (
    id INTEGER NOT NULL PRIMARY KEY,
    family_id INTEGER NOT NULL REFERENCES families (id),
    category_id INTEGER NOT NULL REFERENCES categories (id),
    created_by_user_id INTEGER NOT NULL REFERENCES users (id),
    number_in_category INTEGER NOT NULL,
    title VARCHAR(255) NOT NULL,
    source_file_path TEXT NOT NULL,
    ocr_text TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    UNIQUE (family_id, category_id, number_in_category)
);
CREATE INDEX ix_recipes_family_id ON recipes (family_id);
CREATE INDEX ix_recipes_category_id ON recipes (category_id);
CREATE TABLE ingredient_aliases (
    id INTEGER NOT NULL PRIMARY KEY,
    alias VARCHAR(255) NOT NULL,
    group_id INTEGER NOT NULL REFERENCES ingredient_groups (id)
);
CREATE UNIQUE INDEX ix_ingredient_aliases_alias ON ingredient_aliases (alias);
CREATE TABLE ingredients (
    id INTEGER NOT NULL PRIMARY KEY,
    recipe_id INTEGER NOT NULL REFERENCES recipes (id),
    position INTEGER NOT NULL,
    raw_text TEXT NOT NULL,
    name VARCHAR(255) NOT NULL,
    normalized_name VARCHAR(255) NOT NULL,
    amount FLOAT,
    unit VARCHAR(32)
);
CREATE INDEX ix_ingredients_recipe_id ON ingredients (recipe_id);
CREATE INDEX ix_ingredients_name ON ingredients (name);
CREATE INDEX ix_ingredients_normalized_name ON ingredients (normalized_name);
CREATE TABLE steps (
    id INTEGER NOT NULL PRIMARY KEY,
    recipe_id INTEGER NOT NULL REFERENCES recipes (id),
    position INTEGER NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX ix_steps_recipe_id ON steps (recipe_id);
"""

# Read-only structural evidence from the ignored pre-migration snapshot. No
# application rows were queried or copied into this fixture.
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
    "unique_index_not_constraint": {
        ("categories", "slug"),
        ("ingredient_aliases", "alias"),
        ("ingredient_groups", "canonical_name"),
        ("users", "telegram_user_id"),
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


def _create_previous_snapshot(database_path: Path, ddl: str = PREVIOUS_SNAPSHOT_DDL) -> None:
    with sqlite3.connect(database_path) as connection:
        connection.executescript(ddl)


def _insert_populated_fixture(database_path: Path) -> None:
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO families (id, title, created_at) "
            "VALUES (1, 'synthetic family', '2024-01-02 03:04:05')"
        )
        connection.execute(
            "INSERT INTO categories (id, slug, title, hashtag) "
            "VALUES (1, 'synthetic', 'Synthetic', '#synthetic')"
        )
        connection.execute(
            "INSERT INTO users (id, telegram_user_id, family_id, created_at) "
            "VALUES (1, 1001, 1, '2024-02-03 04:05:06')"
        )
        connection.execute(
            "INSERT INTO recipes "
            "(id, family_id, category_id, created_by_user_id, number_in_category, "
            "title, source_file_path, ocr_text, created_at) "
            "VALUES (1, 1, 1, 1, 1, 'synthetic recipe', 'synthetic.file', "
            "'synthetic ocr', '2024-03-04 05:06:07')"
        )
        connection.execute(
            "INSERT INTO ingredient_groups (id, canonical_name) VALUES (1, 'synthetic group')"
        )
        connection.execute(
            "INSERT INTO ingredient_aliases (id, alias, group_id) VALUES (1, 'alias', 1)"
        )
        connection.execute(
            "INSERT INTO ingredients "
            "(id, recipe_id, position, raw_text, name, normalized_name) "
            "VALUES (1, 1, 1, 'raw', 'name', 'normalized')"
        )
        connection.execute(
            "INSERT INTO steps (id, recipe_id, position, text) VALUES (1, 1, 1, 'step')"
        )
        connection.commit()


def _assert_populated_fixture(database_path: Path) -> None:
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute(
            "SELECT id, title, created_at FROM families"
        ).fetchall() == [(1, "synthetic family", "2024-01-02 03:04:05")]
        assert connection.execute(
            "SELECT id, slug, title, hashtag FROM categories"
        ).fetchall() == [(1, "synthetic", "Synthetic", "#synthetic")]
        assert connection.execute(
            "SELECT id, telegram_user_id, full_name, family_id, created_at FROM users"
        ).fetchall() == [(1, 1001, None, 1, "2024-02-03 04:05:06")]
        assert connection.execute(
            "SELECT id, family_id, category_id, created_by_user_id, "
            "number_in_category, title, source_file_path, ocr_text, created_at FROM recipes"
        ).fetchall() == [
            (
                1,
                1,
                1,
                1,
                1,
                "synthetic recipe",
                "synthetic.file",
                "synthetic ocr",
                "2024-03-04 05:06:07",
            )
        ]
        assert connection.execute(
            "SELECT id, canonical_name FROM ingredient_groups"
        ).fetchall() == [(1, "synthetic group")]
        assert connection.execute(
            "SELECT id, alias, group_id FROM ingredient_aliases"
        ).fetchall() == [(1, "alias", 1)]
        assert connection.execute(
            "SELECT id, recipe_id, position, raw_text, name, normalized_name, amount, unit "
            "FROM ingredients"
        ).fetchall() == [(1, 1, 1, "raw", "name", "normalized", None, None)]
        assert connection.execute(
            "SELECT id, recipe_id, position, text FROM steps"
        ).fetchall() == [(1, 1, 1, "step")]


def test_fresh_database_upgrades_to_head_without_model_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "fresh.db"
    config = _config(database_path, monkeypatch)

    command.upgrade(config, "head")

    assert _current_revision(config) == _head_revision(config) == "0005_draft_recipe_set_null"
    assert _named_indexes(database_path) == _model_index_names()
    assert PREVIOUS_SNAPSHOT_DIFFERENCES_FROM_0001["not_null_columns"] <= _not_null_columns(
        database_path
    )
    command.check(config)


def test_verified_previous_snapshot_can_be_stamped_then_upgraded_without_data_loss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "previous-snapshot.db"
    backup_path = tmp_path / "previous-snapshot.verified.db"
    config = _config(database_path, monkeypatch)
    _create_previous_snapshot(database_path)
    _insert_populated_fixture(database_path)

    assert _named_indexes(database_path) == PREVIOUS_SNAPSHOT_DIFFERENCES_FROM_0001["indexes"]
    backup_module = __import__("app.services.backup_service", fromlist=["create_verified_backup"])
    backup_result = backup_module.create_verified_backup(database_path, backup_path)
    assert backup_result.integrity_check == "ok"
    assert backup_result.foreign_key_violations == 0

    database.assert_schema_matches_models(settings.database_url)
    command.stamp(config, "0001_initial")
    command.upgrade(config, "head")

    assert _current_revision(config) == "0005_draft_recipe_set_null"
    assert _named_indexes(database_path) == _model_index_names()
    _assert_populated_fixture(database_path)
    command.check(config)


@pytest.mark.parametrize(
    "ddl",
    [
        PREVIOUS_SNAPSHOT_DDL.replace(
            "created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL",
            "created_at DATETIME NOT NULL",
            1,
        ),
        PREVIOUS_SNAPSHOT_DDL.replace(
            "created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL",
            "created_at DATETIME DEFAULT 'changed' NOT NULL",
            1,
        ),
        PREVIOUS_SNAPSHOT_DDL.replace(
            "CREATE INDEX ix_steps_recipe_id ON steps (recipe_id);",
            "",
        ),
        PREVIOUS_SNAPSHOT_DDL.replace(
            "family_id INTEGER NOT NULL REFERENCES families (id)",
            "family_id INTEGER NOT NULL REFERENCES categories (id)",
            1,
        ),
        PREVIOUS_SNAPSHOT_DDL.replace(
            "slug VARCHAR(64) NOT NULL,",
            "slug VARCHAR(64) NOT NULL UNIQUE,",
            1,
        ).replace("CREATE UNIQUE INDEX ix_categories_slug ON categories (slug);", ""),
        PREVIOUS_SNAPSHOT_DDL.replace(
            "title VARCHAR(64) NOT NULL,",
            "title VARCHAR(64) NOT NULL CHECK (length(title) > 0),",
            1,
        ),
        PREVIOUS_SNAPSHOT_DDL
        + """
CREATE TRIGGER unexpected_recipe_trigger
AFTER INSERT ON recipes
BEGIN
    SELECT 1;
END;
""",
        PREVIOUS_SNAPSHOT_DDL.replace(
            "slug VARCHAR(64) NOT NULL,",
            "slug VARCHAR(64) NOT NULL,\n"
            "    slug_length INTEGER GENERATED ALWAYS AS (length(slug)) VIRTUAL,",
            1,
        ),
        PREVIOUS_SNAPSHOT_DDL.replace(
            "CREATE INDEX ix_steps_recipe_id ON steps (recipe_id);",
            "CREATE INDEX ix_steps_recipe_id "
            "ON steps (recipe_id COLLATE NOCASE DESC);",
        ),
    ],
    ids=[
        "missing-default",
        "changed-default",
        "missing-index",
        "altered-foreign-key",
        "unique-constraint-instead-of-index",
        "added-check-constraint",
        "unexpected-trigger",
        "added-generated-column",
        "changed-index-collation-and-direction",
    ],
)
def test_schema_stamp_gate_rejects_near_match(tmp_path: Path, ddl: str) -> None:
    database_path = tmp_path / "near-match.db"
    _create_previous_snapshot(database_path, ddl)

    with pytest.raises(database.DatabaseSchemaError, match="structural"):
        database.assert_schema_matches_models(
            f"sqlite+aiosqlite:///{database_path.as_posix()}"
        )


def test_schema_stamp_gate_missing_path_is_read_only(tmp_path: Path) -> None:
    database_path = tmp_path / "missing.db"

    with pytest.raises(database.DatabaseSchemaError, match="does not exist"):
        database.assert_schema_matches_models(
            f"sqlite+aiosqlite:///{database_path.as_posix()}"
        )

    assert not database_path.exists()


def test_populated_0001_upgrade_downgrade_reupgrade_preserves_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "roundtrip.db"
    config = _config(database_path, monkeypatch)
    command.upgrade(config, "0001_initial")
    _insert_populated_fixture(database_path)

    command.upgrade(config, "head")
    _assert_populated_fixture(database_path)
    command.downgrade(config, "0001_initial")
    _assert_populated_fixture(database_path)
    command.upgrade(config, "head")

    _assert_populated_fixture(database_path)
    command.check(config)


@pytest.mark.parametrize(
    "revision",
    [
        "0001_initial",
        "0002_schema_alignment",
        "0003_recipe_drafts",
        "0004_recipe_child_cascades",
    ],
)
def test_each_supported_revision_upgrades_downgrades_and_reupgrades(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    revision: str,
) -> None:
    database_path = tmp_path / f"{revision}-roundtrip.db"
    config = _config(database_path, monkeypatch)

    command.upgrade(config, revision)
    command.upgrade(config, "head")
    command.downgrade(config, revision)
    assert _current_revision(config) == revision
    command.upgrade(config, "head")

    assert _current_revision(config) == "0005_draft_recipe_set_null"
    command.check(config)


def test_alembic_environment_does_not_globally_disable_foreign_keys() -> None:
    migration_environment = (
        PROJECT_ROOT / "app" / "db" / "migrations" / "env.py"
    ).read_text(encoding="utf-8")

    assert "PRAGMA foreign_keys" not in migration_environment


def test_recipe_child_cascade_migration_preserves_rows_and_enforces_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "recipe-child-cascade.db"
    config = _config(database_path, monkeypatch)
    command.upgrade(config, "0003_recipe_drafts")
    _insert_populated_fixture(database_path)

    command.upgrade(config, "head")

    with sqlite3.connect(database_path) as connection:
        ingredient_fk = connection.execute(
            "PRAGMA foreign_key_list('ingredients')"
        ).fetchone()
        step_fk = connection.execute("PRAGMA foreign_key_list('steps')").fetchone()
        assert ingredient_fk is not None and ingredient_fk[6] == "CASCADE"
        assert step_fk is not None and step_fk[6] == "CASCADE"
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("DELETE FROM recipes WHERE id = 1")
        assert connection.execute("SELECT COUNT(*) FROM ingredients").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM steps").fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_upgrade_fails_closed_when_legacy_rows_have_orphan_references(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "legacy-orphans.db"
    config = _config(database_path, monkeypatch)
    command.upgrade(config, "0003_recipe_drafts")
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO ingredients "
            "(id, recipe_id, position, raw_text, name, normalized_name) "
            "VALUES (1, 999999, 1, 'orphan', 'orphan', 'orphan')"
        )
        connection.execute(
            "INSERT INTO recipe_drafts "
            "(id, family_id, user_id, status, payload, source_file_paths, expires_at) "
            "VALUES ('orphan-draft', 888888, 777777, 'reviewing', '{}', '', "
            "'2099-01-01 00:00:00')"
        )
        connection.commit()

    with pytest.raises(RuntimeError, match="foreign key violations"):
        command.upgrade(config, "head")

    assert _current_revision(config) == "0003_recipe_drafts"


def test_draft_recipe_set_null_migration_roundtrip_preserves_saved_draft(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "draft-set-null.db"
    config = _config(database_path, monkeypatch)
    command.upgrade(config, "0004_recipe_child_cascades")
    _insert_populated_fixture(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "INSERT INTO recipe_drafts "
            "(id, family_id, user_id, status, payload, source_file_paths, expires_at, "
            "saved_recipe_id) VALUES ('saved-history', 1, 1, 'saved', '{}', "
            "'synthetic.file', '2099-01-01 00:00:00', 1)"
        )
        connection.commit()

    command.upgrade(config, "head")
    with sqlite3.connect(database_path) as connection:
        draft_fk = next(
            row
            for row in connection.execute("PRAGMA foreign_key_list('recipe_drafts')")
            if row[3] == "saved_recipe_id"
        )
        assert draft_fk[6] == "SET NULL"
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("DELETE FROM recipes WHERE id = 1")
        assert connection.execute(
            "SELECT status, saved_recipe_id FROM recipe_drafts WHERE id = 'saved-history'"
        ).fetchone() == ("saved", None)

    command.downgrade(config, "0004_recipe_child_cascades")
    with sqlite3.connect(database_path) as connection:
        draft_fk = next(
            row
            for row in connection.execute("PRAGMA foreign_key_list('recipe_drafts')")
            if row[3] == "saved_recipe_id"
        )
        assert draft_fk[6] == "NO ACTION"
        assert connection.execute(
            "SELECT status, saved_recipe_id FROM recipe_drafts WHERE id = 'saved-history'"
        ).fetchone() == ("saved", None)


def test_startup_revision_check_refuses_outdated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "outdated.db"
    config = _config(database_path, monkeypatch)
    command.upgrade(config, "0001_initial")

    with pytest.raises(
        database.DatabaseRevisionError,
        match="0001_initial.*0005_draft_recipe_set_null",
    ):
        database.assert_database_revision(settings.database_url)


def test_startup_revision_check_accepts_head_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "current.db"
    config = _config(database_path, monkeypatch)
    command.upgrade(config, "head")

    database.assert_database_revision(settings.database_url)


def test_startup_revision_check_refuses_unversioned_database(tmp_path: Path) -> None:
    database_path = tmp_path / "unversioned.db"
    _create_previous_snapshot(database_path)

    with pytest.raises(database.DatabaseRevisionError, match="unversioned"):
        database.assert_database_revision(
            f"sqlite+aiosqlite:///{database_path.as_posix()}"
        )


def test_startup_revision_check_missing_path_is_read_only(tmp_path: Path) -> None:
    database_path = tmp_path / "missing-runtime.db"

    with pytest.raises(database.DatabaseRevisionError, match="does not exist"):
        database.assert_database_revision(
            f"sqlite+aiosqlite:///{database_path.as_posix()}"
        )

    assert not database_path.exists()
