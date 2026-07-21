import secrets
from copy import deepcopy
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import DraftStatus, Recipe, RecipeDraft, User
from app.db.repositories import commit_write, stable_write
from app.services.recipe_service import FamilyMismatchError, RecipeService


DRAFT_TTL = timedelta(hours=24)


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class DraftNotFoundError(ValueError):
    pass


class DraftUnavailableError(ValueError):
    pass


class DraftStateError(DraftUnavailableError):
    pass


class DraftService:
    def __init__(self, session: AsyncSession):
        self.session = session

    @stable_write
    async def create_draft(
        self,
        family_id: int,
        user_id: int,
        payload: dict,
    ) -> RecipeDraft:
        owner_id = await self.session.scalar(
            select(User.id).where(
                User.id == user_id,
                User.family_id == family_id,
            )
        )
        if owner_id is None:
            raise FamilyMismatchError("Draft owner does not belong to this family.")
        stored_payload = deepcopy(payload)
        source_file_paths = str(stored_payload.pop("source_file_path", ""))
        draft = RecipeDraft(
            id=secrets.token_urlsafe(16),
            family_id=family_id,
            user_id=user_id,
            status=DraftStatus.REVIEWING,
            payload=stored_payload,
            source_file_paths=source_file_paths,
            expires_at=_utcnow() + DRAFT_TTL,
        )
        self.session.add(draft)
        await self.session.flush()
        await commit_write(self.session)
        return draft

    async def get_reviewing_draft(
        self,
        draft_id: str,
        family_id: int,
        user_id: int,
    ) -> RecipeDraft:
        draft = await self.session.scalar(
            select(RecipeDraft).where(
                RecipeDraft.id == draft_id,
                RecipeDraft.family_id == family_id,
                RecipeDraft.user_id == user_id,
                RecipeDraft.status == DraftStatus.REVIEWING,
                RecipeDraft.expires_at > _utcnow(),
            )
        )
        if draft is None:
            raise DraftUnavailableError("Draft is stale or unavailable.")
        return draft

    async def get_owned_draft(
        self,
        draft_id: str,
        family_id: int,
        user_id: int,
    ) -> RecipeDraft:
        """Load an owned draft, including SAVED drafts used for promotion retries."""
        return await self._owned_draft(draft_id, family_id, user_id)

    @stable_write
    async def update_draft_payload(
        self,
        draft_id: str,
        family_id: int,
        user_id: int,
        payload: dict,
    ) -> RecipeDraft:
        stored_payload = deepcopy(payload)
        stored_payload.pop("source_file_path", None)
        result = await self.session.execute(
            update(RecipeDraft)
            .where(
                RecipeDraft.id == draft_id,
                RecipeDraft.family_id == family_id,
                RecipeDraft.user_id == user_id,
                RecipeDraft.status == DraftStatus.REVIEWING,
                RecipeDraft.expires_at > _utcnow(),
            )
            .values(payload=stored_payload, updated_at=_utcnow())
        )
        if result.rowcount != 1:
            raise DraftStateError("Draft is no longer editable.")
        draft = await self._owned_draft(draft_id, family_id, user_id)
        await commit_write(self.session)
        return draft

    @stable_write
    async def cancel_draft(
        self,
        draft_id: str,
        family_id: int,
        user_id: int,
    ) -> bool:
        result = await self.session.execute(
            update(RecipeDraft)
            .where(
                RecipeDraft.id == draft_id,
                RecipeDraft.family_id == family_id,
                RecipeDraft.user_id == user_id,
                RecipeDraft.status == DraftStatus.REVIEWING,
                RecipeDraft.expires_at > _utcnow(),
            )
            .values(status=DraftStatus.CANCELLED, updated_at=_utcnow())
        )
        await commit_write(self.session)
        return result.rowcount == 1

    @stable_write
    async def save_draft(
        self,
        draft_id: str,
        family_id: int,
        user_id: int,
    ) -> Recipe:
        claim = await self.session.execute(
            update(RecipeDraft)
            .where(
                RecipeDraft.id == draft_id,
                RecipeDraft.family_id == family_id,
                RecipeDraft.user_id == user_id,
                RecipeDraft.status == DraftStatus.REVIEWING,
                RecipeDraft.expires_at > _utcnow(),
            )
            .values(status=DraftStatus.SAVING, updated_at=_utcnow())
        )
        if claim.rowcount == 1:
            draft = await self._owned_draft(draft_id, family_id, user_id)
            recipe = await self._create_recipe(draft)
            draft.status = DraftStatus.SAVED
            draft.saved_recipe_id = recipe.id
            await self.session.flush()
            await commit_write(self.session)
            return recipe

        draft = await self._owned_draft(draft_id, family_id, user_id)
        if draft.status is DraftStatus.SAVED and draft.saved_recipe_id is not None:
            recipe = await self.session.scalar(
                select(Recipe)
                .where(
                    Recipe.id == draft.saved_recipe_id,
                    Recipe.family_id == family_id,
                )
                .options(selectinload(Recipe.category))
            )
            if recipe is not None:
                return recipe
        raise DraftUnavailableError("Draft is stale or unavailable.")

    async def _owned_draft(
        self,
        draft_id: str,
        family_id: int,
        user_id: int,
    ) -> RecipeDraft:
        draft = await self.session.scalar(
            select(RecipeDraft).where(
                RecipeDraft.id == draft_id,
                RecipeDraft.family_id == family_id,
                RecipeDraft.user_id == user_id,
            )
        )
        if draft is None:
            raise DraftNotFoundError("Draft does not exist for this owner.")
        return draft

    async def _create_recipe(self, draft: RecipeDraft) -> Recipe:
        payload = draft.payload
        service = RecipeService(self.session)
        category = await service.category_by_id(int(payload["category_id"]))
        if category is None:
            raise DraftUnavailableError("Draft category is unavailable.")
        return await service.create_recipe(
            family_id=draft.family_id,
            created_by_user_id=draft.user_id,
            category=category,
            parsed_recipe=service.parsed_recipe_from_data(payload["parsed_recipe"]),
            source_file_path=draft.source_file_paths,
            ocr_text=str(payload["ocr_text"]),
        )
