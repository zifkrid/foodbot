"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-05-11
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("families", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("title", sa.String(255), nullable=False, unique=True), sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()))
    op.create_table("categories", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("slug", sa.String(64), nullable=False, unique=True), sa.Column("title", sa.String(64), nullable=False), sa.Column("hashtag", sa.String(64), nullable=False, unique=True))
    op.create_table("ingredient_groups", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("canonical_name", sa.String(255), nullable=False, unique=True))
    op.create_table("users", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("telegram_user_id", sa.Integer(), nullable=False, unique=True), sa.Column("full_name", sa.String(255)), sa.Column("family_id", sa.Integer(), sa.ForeignKey("families.id"), nullable=False), sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()))
    op.create_table("recipes", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("family_id", sa.Integer(), sa.ForeignKey("families.id"), nullable=False), sa.Column("category_id", sa.Integer(), sa.ForeignKey("categories.id"), nullable=False), sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False), sa.Column("number_in_category", sa.Integer(), nullable=False), sa.Column("title", sa.String(255), nullable=False), sa.Column("source_file_path", sa.Text(), nullable=False), sa.Column("ocr_text", sa.Text(), nullable=False), sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()), sa.UniqueConstraint("family_id", "category_id", "number_in_category"))
    op.create_table("ingredient_aliases", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("alias", sa.String(255), nullable=False, unique=True), sa.Column("group_id", sa.Integer(), sa.ForeignKey("ingredient_groups.id"), nullable=False))
    op.create_table("ingredients", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id"), nullable=False), sa.Column("position", sa.Integer(), nullable=False), sa.Column("raw_text", sa.Text(), nullable=False), sa.Column("name", sa.String(255), nullable=False), sa.Column("normalized_name", sa.String(255), nullable=False), sa.Column("amount", sa.Float()), sa.Column("unit", sa.String(32)))
    op.create_table("steps", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id"), nullable=False), sa.Column("position", sa.Integer(), nullable=False), sa.Column("text", sa.Text(), nullable=False))


def downgrade() -> None:
    op.drop_table("steps")
    op.drop_table("ingredients")
    op.drop_table("ingredient_aliases")
    op.drop_table("recipes")
    op.drop_table("users")
    op.drop_table("ingredient_groups")
    op.drop_table("categories")
    op.drop_table("families")
