from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "sqlite+aiosqlite:///./healthpilot.db"
    GEMINI_API_KEY: str = ""
    TELEGRAM_BOT_TOKEN: str = ""
    ALLOWED_TELEGRAM_CHAT_IDS: str = ""
    HEALTHPILOT_INGEST_KEY: str = ""

    DEFAULT_USER_NAME: str = "Low Qian Tong"
    DEFAULT_HEIGHT_CM: float = 162.0
    DEFAULT_START_WEIGHT_KG: float = 66.0
    DEFAULT_GOAL_WEIGHT_KG: float = 55.0
    DEFAULT_TIMEZONE: str = "Asia/Singapore"
    DEFAULT_EOD_TIME: str = "21:30"


settings = Settings()
