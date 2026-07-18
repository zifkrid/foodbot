"""cascade recipe deletion to ingredient and step rows

Revision ID: 0004_recipe_child_cascades
Revises: 0003_recipe_drafts
Create Date: 2026-07-18
"""

from alembic import op


revision = "0004_recipe_child_cascades"
down_revision = "0003_recipe_drafts"
branch_labels = None
depends_on = None


_NAMING_CONVENTION = {
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
}


def _replace_recipe_foreign_key(table_name: str, ondelete: str | None) -> None:
    with op.batch_alter_table(
        table_name,
        naming_convention=_NAMING_CONVENTION,
    ) as batch_op:
        batch_op.drop_constraint(
            f"fk_{table_name}_recipe_id_recipes",
            type_="foreignkey",
        )
        batch_op.create_foreign_key(
            f"fk_{table_name}_recipe_id_recipes",
            "recipes",
            ["recipe_id"],
            ["id"],
            ondelete=ondelete,
        )


def upgrade() -> None:
    _replace_recipe_foreign_key("ingredients", "CASCADE")
    _replace_recipe_foreign_key("steps", "CASCADE")


def downgrade() -> None:
    _replace_recipe_foreign_key("steps", None)
    _replace_recipe_foreign_key("ingredients", None)
