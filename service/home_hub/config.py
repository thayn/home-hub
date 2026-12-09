from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ha_url: str = "http://192.168.68.54"
    ha_token: str = ""
    household_file: str = "household.toml"  # people, groups, calendars (git-ignored)
    db_file: str = "data/hub.sqlite"  # chores, ledger, rewards (git-ignored data/)
    tz: str = "America/Los_Angeles"
    anthropic_api_key: str = ""  # empty = assistant switched off; the rest of the hub still works
    agent_model: str = "claude-sonnet-5-5"
    voice_model: str = "tiny.en"  # local speech-to-text; "" = off (also off without the voice extra)
    voice_threads: int = 4
    recipes_allow_private: bool = False  # local testing only: lets recipe fetches reach the LAN


@lru_cache
def get_settings() -> Settings:
    return Settings()
