from app.config import Settings


def test_allowed_ids_parse_from_env_string() -> None:
    settings = Settings(
        BOT_TOKEN="token",
        OWNER_TELEGRAM_USER_ID=1,
        ALLOWED_TELEGRAM_USER_IDS="1, 2,3",
    )
    assert settings.allowed_telegram_user_ids == {1, 2, 3}
