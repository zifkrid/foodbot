"""add identifiable recipe drafts

Revision ID: 0003_recipe_drafts
Revises: 0002_schema_alignment
Create Date: 2026-07-18
"""

from alembic import op
import sqlalchemy as sa


revision = "0003_recipe_drafts"
down_revision = "0002_schema_alignment"
branch_labels = None
depends_on = None


draft_status = sa.Enum(
    "reviewing",
    "saving",
    "saved",
    "cancelled",
    "failed",
    name="draft_status",
    native_enum=False,
    create_constraint=True,
)


def upgrade() -> None:
    op.create_table(
        "recipe_drafts",
        sa.Column("id", sa.String(22), primary_key=True),
        sa.Column("family_id", sa.Integer(), sa.ForeignKey("families.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "status",
            draft_status,
            server_default="reviewing",
            nullable=False,
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("source_file_paths", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("saved_recipe_id", sa.Integer(), sa.ForeignKey("recipes.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("saved_recipe_id"),
    )
    op.create_index(
        "ix_recipe_drafts_expires_at",
        "recipe_drafts",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_recipe_drafts_owner",
        "recipe_drafts",
        ["id", "family_id", "user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_recipe_drafts_owner", table_name="recipe_drafts")
    op.drop_index("ix_recipe_drafts_expires_at", table_name="recipe_drafts")
    op.drop_table("recipe_drafts")
