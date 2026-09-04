from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    bot_token: str = Field(..., alias="BOT_TOKEN")
    database_url: str = Field("sqlite+aiosqlite:///./data/recipes.db", alias="DATABASE_URL")
    upload_dir: Path = Field(Path("./uploads"), alias="UPLOAD_DIR")
    max_upload_size_mb: int = Field(20, alias="MAX_UPLOAD_SIZE_MB")
    file_storage_backend: Literal["local", "s3"] = Field("local", alias="FILE_STORAGE_BACKEND")
    s3_endpoint_url: str = Field("https://s3.cloud.ru", alias="S3_ENDPOINT_URL")
    s3_region: str = Field("ru-central-1", alias="S3_REGION")
    s3_bucket: str | None = Field(None, alias="S3_BUCKET")
    s3_access_key_id: str | None = Field(None, alias="S3_ACCESS_KEY_ID")
    s3_secret_access_key: str | None = Field(None, alias="S3_SECRET_ACCESS_KEY")
    s3_object_prefix: str = Field("recipes", alias="S3_OBJECT_PREFIX")
    allowed_telegram_user_ids: Annotated[set[int], NoDecode] = Field(
        default_factory=set, alias="ALLOWED_TELEGRAM_USER_IDS"
    )
    owner_telegram_user_id: int = Field(..., alias="OWNER_TELEGRAM_USER_ID")
    default_family_title: str = Field("Семейные рецепты", alias="DEFAULT_FAMILY_TITLE")
    use_llm_parser: bool = Field(False, alias="USE_LLM_PARSER")
    openai_api_key: str | None = Field(None, alias="OPENAI_API_KEY")
    openai_model: str = Field("gpt-5.4-mini", alias="OPENAI_MODEL")
    openai_base_url: str | None = Field(None, alias="OPENAI_BASE_URL")
    openai_timeout_seconds: float = Field(30.0, alias="OPENAI_TIMEOUT_SECONDS", gt=0)

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator("allowed_telegram_user_ids", mode="before")
    @classmethod
    def parse_allowed_ids(cls, value: str | list[int] | set[int]) -> set[int]:
        if isinstance(value, set):
            return value
        if isinstance(value, list):
            return {int(item) for item in value}
        return {int(item.strip()) for item in value.split(",") if item.strip()}

    @model_validator(mode="after")
    def validate_storage_settings(self) -> "Settings":
        if self.file_storage_backend != "s3":
            return self
        required = {
            "S3_BUCKET": self.s3_bucket,
            "S3_ACCESS_KEY_ID": self.s3_access_key_id,
            "S3_SECRET_ACCESS_KEY": self.s3_secret_access_key,
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise ValueError(f"S3 backend requires: {', '.join(missing)}")
        return self

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
