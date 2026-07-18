import asyncio
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.db.models import Base


SQLITE_BUSY_TIMEOUT_MS = 5_000

_STAMP_BASELINE_TABLES = frozenset(
    {
        "categories",
        "families",
        "ingredient_aliases",
        "ingredient_groups",
        "ingredients",
        "recipes",
        "steps",
        "users",
    }
)
_STAMP_BASELINE_ON_DELETE = {
    ("ingredients", "recipe_id"): "NO ACTION",
    ("steps", "recipe_id"): "NO ACTION",
}


@event.listens_for(Engine, "connect")
def _enforce_sqlite_connection_policy(dbapi_connection, _connection_record) -> None:
    """Enable integrity checks and a bounded lock wait on every SQLite handle."""
    connection_module = type(dbapi_connection).__module__.lower()
    if "sqlite" not in connection_module:
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
    finally:
        cursor.close()


engine = create_async_engine(settings.database_url, echo=False, future=True)
session_maker = async_sessionmaker(engine, expire_on_commit=False)


class DatabaseRevisionError(RuntimeError):
    """Raised when the runtime database is not at the application schema head."""


class DatabaseSchemaError(RuntimeError):
    """Raised when an unversioned database differs from model metadata."""


def _sync_database_url(database_url: str) -> str:
    url = make_url(database_url)
    return str(url.set(drivername=url.get_backend_name()))


def _migration_config(database_url: str) -> Config:
    project_root = Path(__file__).resolve().parents[2]
    config = Config(str(project_root / "alembic.ini"))
    config.set_main_option("script_location", str(project_root / "app/db/migrations"))
    config.set_main_option("sqlalchemy.url", _sync_database_url(database_url))
    return config


def _sqlite_database_path(database_url: str) -> Path:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise DatabaseSchemaError("Exact schema gate requires a file-backed SQLite database.")
    return Path(url.database).resolve()


def _normalized_default(value: object) -> str | None:
    if value is None:
        return None
    normalized = re.sub(r"\s+", " ", str(value).strip()).upper()
    while normalized.startswith("(") and normalized.endswith(")"):
        normalized = normalized[1:-1].strip()
    return normalized


def _normalized_sql(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).upper()


def _check_constraints(create_table_sql: str) -> tuple[str, ...]:
    checks: list[str] = []
    upper_sql = create_table_sql.upper()
    position = 0
    while True:
        match = re.search(r"\bCHECK\s*\(", upper_sql[position:])
        if match is None:
            break
        opening = position + match.end() - 1
        depth = 1
        quote: str | None = None
        cursor = opening + 1
        while cursor < len(create_table_sql) and depth:
            character = create_table_sql[cursor]
            if quote is not None:
                if character == quote:
                    if cursor + 1 < len(create_table_sql) and create_table_sql[cursor + 1] == quote:
                        cursor += 1
                    else:
                        quote = None
            elif character in {"'", '"'}:
                quote = character
            elif character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
            cursor += 1
        if depth:
            raise DatabaseSchemaError("Could not parse SQLite CHECK constraint safely.")
        checks.append(_normalized_sql(create_table_sql[opening + 1 : cursor - 1]))
        position = cursor
    return tuple(sorted(checks))


def _top_level_definitions(create_table_sql: str) -> tuple[str, ...]:
    opening = create_table_sql.find("(")
    if opening < 0:
        return ()
    definitions: list[str] = []
    depth = 1
    quote: str | None = None
    start = opening + 1
    cursor = start
    while cursor < len(create_table_sql) and depth:
        character = create_table_sql[cursor]
        if quote is not None:
            if character == quote:
                if cursor + 1 < len(create_table_sql) and create_table_sql[cursor + 1] == quote:
                    cursor += 1
                else:
                    quote = None
        elif character in {"'", '"', "`"}:
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                definition = create_table_sql[start:cursor].strip()
                if definition:
                    definitions.append(definition)
                break
        elif character == "," and depth == 1:
            definitions.append(create_table_sql[start:cursor].strip())
            start = cursor + 1
        cursor += 1
    if depth:
        raise DatabaseSchemaError("Could not parse SQLite table definition safely.")
    return tuple(definitions)


def _generated_columns(create_table_sql: str) -> tuple[str, ...]:
    return tuple(
        sorted(
            _normalized_sql(definition)
            for definition in _top_level_definitions(create_table_sql)
            if re.search(r"\bGENERATED\s+ALWAYS\s+AS\s*\(", definition, re.IGNORECASE)
            or re.search(r"\bAS\s*\(", definition, re.IGNORECASE)
        )
    )


def _sqlite_structure(connection: sqlite3.Connection) -> dict[str, object]:
    table_rows = [
        (row[0], row[1])
        for row in connection.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        if row[0] != "alembic_version"
    ]
    tables = [row[0] for row in table_rows]
    structure: dict[str, object] = {"tables": tuple(tables)}
    structure["triggers"] = tuple(
        (
            row[0],
            row[1],
            _normalized_sql(row[2] or ""),
        )
        for row in connection.execute(
            "SELECT name, tbl_name, sql FROM sqlite_master "
            "WHERE type='trigger' ORDER BY name"
        )
    )
    for table, create_table_sql in table_rows:
        quoted = table.replace('"', '""')
        columns = tuple(
            (
                row[1],
                re.sub(r"\s+", " ", row[2].strip()).upper(),
                bool(row[3]),
                _normalized_default(row[4]),
                row[5],
                row[6],
            )
            for row in connection.execute(f'PRAGMA table_xinfo("{quoted}")')
        )
        indexes = []
        for row in connection.execute(f'PRAGMA index_list("{quoted}")'):
            index_name = row[1]
            index_quoted = index_name.replace('"', '""')
            indexed_columns = tuple(
                (
                    index_row[0],
                    index_row[1],
                    index_row[2],
                    bool(index_row[3]),
                    index_row[4],
                    bool(index_row[5]),
                )
                for index_row in connection.execute(f'PRAGMA index_xinfo("{index_quoted}")')
            )
            origin = row[3]
            indexes.append(
                (
                    index_name if origin == "c" else None,
                    bool(row[2]),
                    origin,
                    bool(row[4]),
                    indexed_columns,
                )
            )
        foreign_keys = tuple(
            sorted(
                (
                    row[3],
                    row[2],
                    row[4],
                    row[5],
                    row[6],
                    row[7],
                )
                for row in connection.execute(f'PRAGMA foreign_key_list("{quoted}")')
            )
        )
        structure[table] = {
            "columns": columns,
            "indexes": tuple(sorted(indexes, key=repr)),
            "foreign_keys": foreign_keys,
            "checks": _check_constraints(create_table_sql or ""),
            "generated_columns": _generated_columns(create_table_sql or ""),
        }
    return structure


def _expected_sqlite_structure() -> dict[str, object]:
    expected_engine = create_engine("sqlite://")
    try:
        stamp_baseline = MetaData()
        for table in Base.metadata.sorted_tables:
            if table.name in _STAMP_BASELINE_TABLES:
                table.to_metadata(stamp_baseline)
        stamp_baseline.create_all(expected_engine)
        raw_connection = expected_engine.raw_connection()
        try:
            structure = _sqlite_structure(raw_connection.driver_connection)
        finally:
            raw_connection.close()
        # The stamp gate compares an unversioned historical snapshot with the
        # 0001 baseline. Later Alembic revisions remain the sole authority for
        # changes such as the 0004 delete actions represented in current models.
        for (table_name, column_name), action in _STAMP_BASELINE_ON_DELETE.items():
            table = structure[table_name]
            assert isinstance(table, dict)
            table["foreign_keys"] = tuple(
                (
                    source_column,
                    target_table,
                    target_column,
                    on_update,
                    action if source_column == column_name else on_delete,
                    match,
                )
                for (
                    source_column,
                    target_table,
                    target_column,
                    on_update,
                    on_delete,
                    match,
                ) in table["foreign_keys"]
            )
        return structure
    finally:
        expected_engine.dispose()


def assert_database_revision(database_url: str) -> None:
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite" and url.database != ":memory:":
        if not url.database:
            raise DatabaseRevisionError("SQLite database path is missing.")
        database_path = Path(url.database).resolve()
        if not database_path.is_file():
            raise DatabaseRevisionError(f"SQLite database does not exist: {database_path}")

    config = _migration_config(database_url)
    expected_heads = set(ScriptDirectory.from_config(config).get_heads())
    sync_engine = create_engine(_sync_database_url(database_url))
    try:
        with sync_engine.connect() as connection:
            current_heads = set(MigrationContext.configure(connection).get_current_heads())
    finally:
        sync_engine.dispose()

    if current_heads != expected_heads:
        current = ", ".join(sorted(current_heads)) or "unversioned"
        expected = ", ".join(sorted(expected_heads))
        raise DatabaseRevisionError(
            f"Database revision is {current}; expected {expected}. "
            "Create a verified backup, then run the documented Alembic operator procedure."
        )


def assert_schema_matches_models(database_url: str) -> None:
    database_path = _sqlite_database_path(database_url)
    if not database_path.is_file():
        raise DatabaseSchemaError(f"SQLite database does not exist: {database_path}")

    with closing(
        sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
    ) as connection:
        actual = _sqlite_structure(connection)
    expected = _expected_sqlite_structure()
    if actual != expected:
        raise DatabaseSchemaError(
            "Database has structural differences from the approved stamp baseline; "
            "refusing to authorize an Alembic stamp."
        )


async def init_db() -> None:
    await asyncio.to_thread(assert_database_revision, settings.database_url)
