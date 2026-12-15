from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", case_sensitive=False)

    app_name: str = "Doctor CRM AI Calling"
    environment: str = "development"
    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://doccrm:local-only-change-me@127.0.0.1:5433/doccrm"
    )
    jwt_secret: SecretStr | None = None
    encryption_key: SecretStr | None = None
    cors_origins: str = "http://localhost:5173,https://clinicapp.bsgdigitalmedia.com"
    sentry_dsn: str = ""
    rate_limit_login_per_min: int = 30
    rate_limit_hooks_per_min: int = 120



settings = Settings()
