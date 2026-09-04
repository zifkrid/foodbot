import pytest
from pydantic import ValidationError

from app.config import Settings


def test_allowed_ids_parse_from_env_string() -> None:
    settings = Settings(
        BOT_TOKEN="token",
        OWNER_TELEGRAM_USER_ID=1,
        ALLOWED_TELEGRAM_USER_IDS="1, 2,3",
    )
    assert settings.allowed_telegram_user_ids == {1, 2, 3}


def test_s3_backend_requires_complete_connection_settings() -> None:
    with pytest.raises(ValidationError, match="S3_BUCKET"):
        Settings(
            BOT_TOKEN="token",
            OWNER_TELEGRAM_USER_ID=1,
            FILE_STORAGE_BACKEND="s3",
        )


def test_local_backend_does_not_require_s3_settings() -> None:
    settings = Settings(
        BOT_TOKEN="token",
        OWNER_TELEGRAM_USER_ID=1,
        FILE_STORAGE_BACKEND="local",
    )

    assert settings.file_storage_backend == "local"
