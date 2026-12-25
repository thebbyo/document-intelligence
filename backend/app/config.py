from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str = "postgresql://docintel:docintel@db:5432/docintel"
    data_dir: Path = Path("/data")
    model_dir: Path = Path("/opt/models")
    static_dir: Path = Path("static")

    # Access. With no keys set the API is open, which is only safe on localhost.
    api_keys: str = Field("", description="Comma separated name:key pairs")
    session_hours: int = 12
    cookie_secure: bool = False
    rate_limit_per_minute: int = 600

    # Upload limits.
    max_file_mb: int = 200
    max_files_per_upload: int = 50
    max_request_mb: int = 1000
    max_pages: int = 5000
    max_sheet_rows: int = 200_000
    max_image_pixels: int = 120_000_000

    # Work.
    worker_processes: int = 4
    chunk_pages: int = 10
    job_timeout_s: int = 300
    job_max_attempts: int = 3

    # OCR.
    ocr_languages: str = "eng"
    ocr_dpi: int = 200
    ocr_retry_below: float = 0.8

    # AI. "auto" sends only the records the rules are unsure about.
    ai_provider: Literal["none", "anthropic", "bedrock", "openai"] = "none"
    ai_mode: Literal["auto", "always"] = "auto"
    ai_model: str = "claude-opus-5-6"
    ai_base_url: str = "https://api.openai.com/v1"
    ai_api_key: SecretStr = SecretStr("")
    ai_region: str = "us-east-1"  # Bedrock only; its credentials come from the usual AWS variables
    ai_timeout_s: int = 120
    ai_max_chars: int = 60_000
    # Also shows Claude the picture of a scanned page. Off: it gained one point on receipts for three times the cost.
    ai_vision: bool = False
    ai_max_pictures: int = 5

    review_below: float = 0.6

    @property
    def keyring(self) -> dict[str, str]:
        """Maps each API key to the name recorded in the audit trail."""
        ring = {}
        for pair in filter(None, (p.strip() for p in self.api_keys.split(","))):
            name, sep, key = pair.partition(":")
            if not sep or len(key) < 16:
                raise ValueError("API_KEYS entries must look like name:key with a key of 16+ characters")
            ring[key] = name
        return ring


@lru_cache
def settings() -> Settings:
    return Settings()
