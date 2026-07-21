from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from app.services import file_cleanup_service as cleanup_module


@pytest.mark.asyncio
async def test_dry_run_entrypoint_uses_complete_snapshot_and_creates_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "missing"
    owners = {"a" * 32: 7}
    captured: dict[str, object] = {}

    async def no_init() -> None:
        return None

    async def snapshot(_cleanup):
        return owners

    original = cleanup_module.FileCleanupService.scan_orphans

    def scan(self, **kwargs):
        captured.update(kwargs)
        return original(self, **kwargs)

    from app.config import settings
    from app.db import database

    monkeypatch.setattr(settings, "upload_dir", root)
    monkeypatch.setattr(database, "init_db", no_init)
    monkeypatch.setattr(cleanup_module, "active_source_owners", snapshot)
    monkeypatch.setattr(cleanup_module.FileCleanupService, "scan_orphans", scan)

    assert await cleanup_module.run_cleanup(["--dry-run", "--max-age-hours", "2"]) == 0

    output = json.loads(capsys.readouterr().out.splitlines()[0])
    assert output == {"mode": "dry-run", "sources": []}
    assert captured["active_sources"] == owners
    assert captured["max_age"] == timedelta(hours=2)
    assert not root.exists()


def test_entrypoint_maps_singleton_contention_to_nonzero(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def fail(_argv=None):
        raise TimeoutError("cleanup lifecycle lock is busy")

    monkeypatch.setattr(cleanup_module, "run_cleanup", fail)

    assert cleanup_module.main(["--apply"]) == 2
    assert "cleanup lifecycle lock is busy" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_global_ownership_snapshot_includes_recipe_sets_and_active_drafts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db import database
    from app.db.models import (
        Base,
        Category,
        DraftStatus,
        Family,
        Recipe,
        RecipeDraft,
        User,
    )
    from app.services.file_cleanup_service import FileCleanupService

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'owners.db').as_posix()}"
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    (tmp_path / "uploads").mkdir()
    cleanup = FileCleanupService(tmp_path / "uploads")
    storage = cleanup.storage
    source_ids = {name: char * 32 for name, char in zip(
        ("recipe", "reviewing", "saving", "cancelled", "expired", "saved"),
        "abcdef",
    )}
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="Owners")
            session.add(family)
            await session.flush()
            user = User(telegram_user_id=501, family_id=family.id)
            category = Category(slug="owners", title="Owners", hashtag="#owners")
            session.add_all([user, category])
            await session.flush()
            recipe_path = storage.sources_dir / f"{source_ids['recipe']}.jpg"
            session.add_all(
                [
                    Recipe(
                        family_id=family.id,
                        category_id=category.id,
                        created_by_user_id=user.id,
                        number_in_category=number,
                        title=f"R{number}",
                        source_file_path=str(recipe_path),
                        ocr_text="x",
                    )
                    for number in (1, 2)
                ]
            )
            future = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
            past = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
            for index, (name, status, expiry) in enumerate(
                (
                    ("reviewing", DraftStatus.REVIEWING, future),
                    ("saving", DraftStatus.SAVING, future),
                    ("cancelled", DraftStatus.CANCELLED, future),
                    ("expired", DraftStatus.REVIEWING, past),
                    ("saved", DraftStatus.SAVED, future),
                ),
                start=1,
            ):
                source_id = source_ids[name]
                session.add(
                    RecipeDraft(
                        id=f"draft-{index}",
                        family_id=family.id,
                        user_id=user.id,
                        status=status,
                        payload={"source_handles": [{"source_id": source_id, "suffix": ".jpg"}]},
                        source_file_paths=str(storage.quarantine_dir / f"{source_id}.jpg"),
                        expires_at=expiry,
                    )
                )
            await session.commit()

        monkeypatch.setattr(database, "session_maker", sessions)
        snapshot = await cleanup_module.active_source_owners(cleanup)

        assert snapshot.recipe_owners[source_ids["recipe"]] == frozenset({1, 2})
        assert snapshot.draft_owners[source_ids["reviewing"]] == frozenset({"draft-1"})
        assert snapshot.draft_owners[source_ids["saving"]] == frozenset({"draft-2"})
        assert source_ids["cancelled"] not in snapshot.draft_owners
        assert source_ids["expired"] not in snapshot.draft_owners
        assert source_ids["saved"] not in snapshot.draft_owners
    finally:
        await engine.dispose()
