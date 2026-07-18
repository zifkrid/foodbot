from datetime import datetime
from enum import Enum as PyEnum

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class DraftStatus(str, PyEnum):
    REVIEWING = "reviewing"
    SAVING = "saving"
    SAVED = "saved"
    CANCELLED = "cancelled"
    FAILED = "failed"


class Family(Base):
    __tablename__ = "families"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    users: Mapped[list["User"]] = relationship(back_populates="family")
    recipes: Mapped[list["Recipe"]] = relationship(back_populates="family")
    recipe_drafts: Mapped[list["RecipeDraft"]] = relationship(back_populates="family")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    family_id: Mapped[int] = mapped_column(ForeignKey("families.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    family: Mapped[Family] = relationship(back_populates="users")
    recipes: Mapped[list["Recipe"]] = relationship(back_populates="created_by")
    recipe_drafts: Mapped[list["RecipeDraft"]] = relationship(back_populates="user")


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(64))
    hashtag: Mapped[str] = mapped_column(String(64), unique=True)

    recipes: Mapped[list["Recipe"]] = relationship(back_populates="category")


class Recipe(Base):
    __tablename__ = "recipes"
    __table_args__ = (UniqueConstraint("family_id", "category_id", "number_in_category"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    family_id: Mapped[int] = mapped_column(ForeignKey("families.id"), index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    number_in_category: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(255))
    source_file_path: Mapped[str] = mapped_column(Text)
    ocr_text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    family: Mapped[Family] = relationship(back_populates="recipes")
    category: Mapped[Category] = relationship(back_populates="recipes")
    created_by: Mapped[User] = relationship(back_populates="recipes")
    ingredients: Mapped[list["Ingredient"]] = relationship(
        back_populates="recipe", cascade="all, delete-orphan", order_by="Ingredient.position"
    )
    steps: Mapped[list["Step"]] = relationship(
        back_populates="recipe", cascade="all, delete-orphan", order_by="Step.position"
    )
    source_draft: Mapped["RecipeDraft | None"] = relationship(back_populates="saved_recipe")


class RecipeDraft(Base):
    __tablename__ = "recipe_drafts"
    __table_args__ = (
        UniqueConstraint("saved_recipe_id"),
        Index("ix_recipe_drafts_owner", "id", "family_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(22), primary_key=True)
    family_id: Mapped[int] = mapped_column(ForeignKey("families.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[DraftStatus] = mapped_column(
        Enum(
            DraftStatus,
            name="draft_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        default=DraftStatus.REVIEWING,
        server_default=DraftStatus.REVIEWING.value,
    )
    payload: Mapped[dict] = mapped_column(JSON)
    source_file_paths: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    saved_recipe_id: Mapped[int | None] = mapped_column(
        ForeignKey("recipes.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
    )

    family: Mapped[Family] = relationship(back_populates="recipe_drafts")
    user: Mapped[User] = relationship(back_populates="recipe_drafts")
    saved_recipe: Mapped[Recipe | None] = relationship(back_populates="source_draft")


class IngredientGroup(Base):
    __tablename__ = "ingredient_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_name: Mapped[str] = mapped_column(String(255), unique=True, index=True)

    aliases: Mapped[list["IngredientAlias"]] = relationship(back_populates="group")


class IngredientAlias(Base):
    __tablename__ = "ingredient_aliases"

    id: Mapped[int] = mapped_column(primary_key=True)
    alias: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("ingredient_groups.id"))

    group: Mapped[IngredientGroup] = relationship(back_populates="aliases")


class Ingredient(Base):
    __tablename__ = "ingredients"

    id: Mapped[int] = mapped_column(primary_key=True)
    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"),
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer)
    raw_text: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(String(255), index=True)
    normalized_name: Mapped[str] = mapped_column(String(255), index=True)
    amount: Mapped[float | None] = mapped_column(nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)

    recipe: Mapped[Recipe] = relationship(back_populates="ingredients")


class Step(Base):
    __tablename__ = "steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"),
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)

    recipe: Mapped[Recipe] = relationship(back_populates="steps")
