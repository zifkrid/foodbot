"""align the versioned schema with SQLAlchemy metadata

Revision ID: 0002_schema_alignment
Revises: 0001_initial
Create Date: 2026-07-18
"""

from contextlib import contextmanager

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0002_schema_alignment"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


_NAMING_CONVENTION = {
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}

_UNIQUE_INDEXES = {
    "ix_categories_slug": ("categories", ["slug"]),
    "ix_ingredient_aliases_alias": ("ingredient_aliases", ["alias"]),
    "ix_ingredient_groups_canonical_name": ("ingredient_groups", ["canonical_name"]),
    "ix_users_telegram_user_id": ("users", ["telegram_user_id"]),
}

_NON_UNIQUE_INDEXES = {
    "ix_ingredients_name": ("ingredients", ["name"]),
    "ix_ingredients_normalized_name": ("ingredients", ["normalized_name"]),
    "ix_ingredients_recipe_id": ("ingredients", ["recipe_id"]),
    "ix_recipes_category_id": ("recipes", ["category_id"]),
    "ix_recipes_family_id": ("recipes", ["family_id"]),
    "ix_steps_recipe_id": ("steps", ["recipe_id"]),
    "ix_users_family_id": ("users", ["family_id"]),
}

_LEGACY_UNIQUE_COLUMNS = {
    "categories": "slug",
    "ingredient_aliases": "alias",
    "ingredient_groups": "canonical_name",
    "users": "telegram_user_id",
}

_NOT_NULL_TIMESTAMPS = {
    "families": "created_at",
    "recipes": "created_at",
    "users": "created_at",
}


def _existing_index_names(table_name: str) -> set[str]:
    return {
        index["name"]
        for index in inspect(op.get_bind()).get_indexes(table_name)
        if index["name"] is not None
    }


def _has_unique_constraint(table_name: str, column_name: str) -> bool:
    return any(
        constraint.get("column_names") == [column_name]
        for constraint in inspect(op.get_bind()).get_unique_constraints(table_name)
    )


def _is_nullable(table_name: str, column_name: str) -> bool:
    columns = inspect(op.get_bind()).get_columns(table_name)
    return next(column["nullable"] for column in columns if column["name"] == column_name)


def _assert_no_foreign_key_violations() -> None:
    violations = op.get_bind().exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(
            f"Migration refused: {len(violations)} foreign key violations exist."
        )


@contextmanager
def _sqlite_batch_foreign_keys_disabled():
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        yield
        return
    migration_context = op.get_context()
    with migration_context.autocommit_block():
        bind.exec_driver_sql("PRAGMA foreign_keys=OFF")
    try:
        yield
    finally:
        with migration_context.autocommit_block():
            bind.exec_driver_sql("PRAGMA foreign_keys=ON")


def upgrade() -> None:
    _assert_no_foreign_key_violations()
    for table_name in (
        "families",
        "categories",
        "ingredient_groups",
        "users",
        "recipes",
        "ingredient_aliases",
    ):
        unique_column = _LEGACY_UNIQUE_COLUMNS.get(table_name)
        drop_legacy_unique = bool(
            unique_column and _has_unique_constraint(table_name, unique_column)
        )
        timestamp_column = _NOT_NULL_TIMESTAMPS.get(table_name)
        make_timestamp_not_null = bool(
            timestamp_column and _is_nullable(table_name, timestamp_column)
        )
        if not drop_legacy_unique and not make_timestamp_not_null:
            continue

        with _sqlite_batch_foreign_keys_disabled():
            with op.batch_alter_table(
                table_name,
                naming_convention=_NAMING_CONVENTION,
            ) as batch_op:
                if drop_legacy_unique and unique_column:
                    batch_op.drop_constraint(
                        f"uq_{table_name}_{unique_column}",
                        type_="unique",
                    )
                if make_timestamp_not_null and timestamp_column:
                    batch_op.alter_column(
                        timestamp_column,
                        existing_type=sa.DateTime(),
                        nullable=False,
                    )

    for index_name, (table_name, columns) in _UNIQUE_INDEXES.items():
        if index_name not in _existing_index_names(table_name):
            op.create_index(index_name, table_name, columns, unique=True)

    for index_name, (table_name, columns) in _NON_UNIQUE_INDEXES.items():
        if index_name not in _existing_index_names(table_name):
            op.create_index(index_name, table_name, columns, unique=False)


def downgrade() -> None:
    _assert_no_foreign_key_violations()
    all_indexes = {**_UNIQUE_INDEXES, **_NON_UNIQUE_INDEXES}
    for index_name, (table_name, _) in reversed(list(all_indexes.items())):
        if index_name in _existing_index_names(table_name):
            op.drop_index(index_name, table_name=table_name)

    for table_name in (
        "families",
        "categories",
        "ingredient_groups",
        "users",
        "recipes",
        "ingredient_aliases",
    ):
        unique_column = _LEGACY_UNIQUE_COLUMNS.get(table_name)
        timestamp_column = _NOT_NULL_TIMESTAMPS.get(table_name)
        with _sqlite_batch_foreign_keys_disabled():
            with op.batch_alter_table(
                table_name,
                naming_convention=_NAMING_CONVENTION,
            ) as batch_op:
                if unique_column:
                    batch_op.create_unique_constraint(
                        f"uq_{table_name}_{unique_column}",
                        [unique_column],
                    )
                if timestamp_column:
                    batch_op.alter_column(
                        timestamp_column,
                        existing_type=sa.DateTime(),
                        nullable=True,
                    )
