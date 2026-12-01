from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ha_url: str = "http://192.168.68.54"
    ha_token: str = ""
    ha_calendars: str = ""  # comma-separated calendar entity IDs
    tz: str = "America/Los_Angeles"
    anthropic_api_key: str = ""

    @property
    def calendar_ids(self) -> list[str]:
        return [c.strip() for c in self.ha_calendars.split(",") if c.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
