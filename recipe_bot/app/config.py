from functools import lru_cache
import os
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    bot_token: str = Field(..., alias="BOT_TOKEN")
    database_url: str = Field("sqlite+aiosqlite:///./data/recipes.db", alias="DATABASE_URL")
    upload_dir: Path = Field(Path("./uploads"), alias="UPLOAD_DIR")
    max_upload_size_mb: int = Field(20, alias="MAX_UPLOAD_SIZE_MB", gt=0)
    max_pdf_pages: int = Field(12, alias="MAX_PDF_PAGES", gt=0)
    max_image_pixels: int = Field(24_000_000, alias="MAX_IMAGE_PIXELS", gt=0)
    max_ocr_chars: int = Field(50_000, alias="MAX_OCR_CHARS", gt=0)
    ocr_timeout_seconds: float = Field(45.0, alias="OCR_TIMEOUT_SECONDS", gt=0)
    ocr_max_workers: int = Field(2, alias="OCR_MAX_WORKERS", gt=0)
    ocr_pdf_dpi: int = Field(150, alias="OCR_PDF_DPI", gt=0)
    source_delete_retention_days: int = Field(7, alias="SOURCE_DELETE_RETENTION_DAYS", ge=0)
    allowed_telegram_user_ids: Annotated[set[int], NoDecode] = Field(
        default_factory=set, alias="ALLOWED_TELEGRAM_USER_IDS"
    )
    owner_telegram_user_id: int = Field(..., alias="OWNER_TELEGRAM_USER_ID")
    default_family_title: str = Field("Семейные рецепты", alias="DEFAULT_FAMILY_TITLE")
    use_llm_parser: bool = Field(False, alias="USE_LLM_PARSER")
    openai_api_key: str | None = Field(None, alias="OPENAI_API_KEY")
    openai_model: str = Field("gpt-5.4-mini", alias="OPENAI_MODEL")
    openai_base_url: str | None = Field(None, alias="OPENAI_BASE_URL")
    llm_timeout_seconds: float = Field(30.0, alias="LLM_TIMEOUT_SECONDS", gt=0)
    llm_max_input_chars: int = Field(50_000, alias="LLM_MAX_INPUT_CHARS", gt=0)
    llm_max_attempts: int = Field(2, alias="LLM_MAX_ATTEMPTS", gt=0)
    heartbeat_path: Path = Field(Path("./data/heartbeat.json"), alias="HEARTBEAT_PATH")
    heartbeat_interval_seconds: float = Field(
        15.0, alias="HEARTBEAT_INTERVAL_SECONDS", gt=0
    )
    heartbeat_max_age_seconds: float = Field(
        60.0, alias="HEARTBEAT_MAX_AGE_SECONDS", gt=0
    )

    model_config = SettingsConfigDict(
        env_file=os.environ.get("FOODBOT_ENV_FILE", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("allowed_telegram_user_ids", mode="before")
    @classmethod
    def parse_allowed_ids(cls, value: str | list[int] | set[int]) -> set[int]:
        if isinstance(value, set):
            return value
        if isinstance(value, list):
            return {int(item) for item in value}
        return {int(item.strip()) for item in value.split(",") if item.strip()}

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
