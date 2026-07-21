from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import main as main_module


@pytest.mark.asyncio
async def test_schema_validation_precedes_the_first_ready_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert hasattr(
        main_module, "supervise_with_heartbeat"
    ), "main does not start the fail-closed heartbeat supervisor"
    calls: list[str] = []

    async def validate_schema() -> None:
        calls.append("schema")

    polling = AsyncMock()
    dispatcher = SimpleNamespace(start_polling=polling)

    async def supervise(awaitable, heartbeat_path, interval_seconds) -> None:
        calls.append("heartbeat")
        assert calls == ["schema", "heartbeat"]
        await awaitable

    monkeypatch.setattr(main_module, "init_db", validate_schema)
    monkeypatch.setattr(main_module, "build_dispatcher", lambda: dispatcher)
    monkeypatch.setattr(main_module, "Bot", lambda token: object())
    monkeypatch.setattr(main_module, "supervise_with_heartbeat", supervise)

    await main_module.main()

    polling.assert_awaited_once()
    assert calls == ["schema", "heartbeat"]
