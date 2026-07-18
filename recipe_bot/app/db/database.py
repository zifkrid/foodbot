import asyncio
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.db.models import Base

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


def assert_database_revision(database_url: str) -> None:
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
    sync_engine = create_engine(_sync_database_url(database_url))
    try:
        with sync_engine.connect() as connection:
            context = MigrationContext.configure(connection)
            differences = compare_metadata(context, Base.metadata)
    finally:
        sync_engine.dispose()

    if differences:
        raise DatabaseSchemaError(
            f"Database has {len(differences)} structural difference(s) from model metadata; "
            "refusing to authorize an Alembic stamp."
        )


async def init_db() -> None:
    await asyncio.to_thread(assert_database_revision, settings.database_url)
