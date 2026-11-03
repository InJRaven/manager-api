from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ADMIN_ENV: str = Field(default="prod", description="'dev' enables /api/docs and OpenAPI UI")
    ADMIN_DB_PATH: str = Field(default="data/admin.db")
    DATABASE_URL: str = Field(
        default="",
        description="Shared PostgreSQL, e.g. postgresql+psycopg://user:pass@postgres:5432/vhps. Empty = SQLite at ADMIN_DB_PATH.",
    )
    ADMIN_SESSION_SECRET: str = Field(default="default-insecure-secret-key-change-me-12345")
    ADMIN_TIMEZONE: str = Field(default="Asia/Ho_Chi_Minh")

    CANVA_API_URL: str = Field(default="http://vhps-canva-api:8080/v1")
    CANVA_API_SECRET: str = Field(default="")
    CANVA_EVENT_SECRET: str = Field(default="")
    CANVA_DEFAULT_POOL: str = Field(default="PRO")

    EVENT_POLL_SECONDS: int = Field(default=60)
    TELEGRAM_BOT_TOKEN: str = Field(default="")
    TELEGRAM_OWNER_IDS: str = Field(default="", description="Comma-separated telegram user IDs for bootstrap")
    LOW_STOCK_THRESHOLD: int = Field(default=3)
    DAILY_SUMMARY_AT: str = Field(default="08:00")
    HEALTH_POLL_SECONDS: int = Field(default=60)

    @property
    def is_dev(self) -> bool:
        return self.ADMIN_ENV.lower() == "dev"

    @property
    def owner_telegram_ids(self) -> list[int]:
        if not self.TELEGRAM_OWNER_IDS.strip():
            return []
        res = []
        for s in self.TELEGRAM_OWNER_IDS.split(","):
            s = s.strip()
            if s.isdigit():
                res.append(int(s))
        return res

    @property
    def database_url(self) -> str:
        return self.DATABASE_URL.strip() or self.sqlite_url

    @property
    def sqlite_url(self) -> str:
        # SQLite connection url with absolute path
        db_path = Path(self.ADMIN_DB_PATH)
        if not db_path.is_absolute():
            # relative to current working directory
            db_path = Path.cwd() / db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{db_path.as_posix()}"


settings = Settings()
