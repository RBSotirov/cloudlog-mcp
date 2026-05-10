from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="CLOUDLOG_",
        case_sensitive=False,
        extra="ignore",
    )

    base_url: str = Field(..., description="Cloudlog base URL ending in /index.php")
    api_key: str = Field(..., description="Cloudlog API key")
    default_station_id: int = 1
    default_logbook_slug: str = ""
    cache_ttl_seconds: int = 300
    http_timeout: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
