from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", case_sensitive=False)

    app_name: str = "Doctor CRM AI Calling"
    environment: str = Field(
        default="development",
        validation_alias=AliasChoices("ENVIRONMENT", "APP_ENV"),
    )
    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://doccrm:local-only-change-me@127.0.0.1:5433/doccrm"
    )
    jwt_secret: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("JWT_SECRET", "SECRET_KEY")
    )
    encryption_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ENCRYPTION_KEY", "FERNET_KEY")
    )
    meta_graph_base_url: str = "https://graph.facebook.com/v21.0"
    meta_app_secret: SecretStr | None = None
    cors_origins: str = "http://localhost:5173,https://clinicapp.bsgdigitalmedia.com"
    sentry_dsn: str = ""
    rate_limit_login_per_min: int = 30
    rate_limit_hooks_per_min: int = 120


def validate_production_secrets() -> None:
    if settings.environment.lower() == "production":
        if not settings.jwt_secret or not settings.jwt_secret.get_secret_value().strip():
            raise RuntimeError("JWT_SECRET must be set in production")
        if not settings.encryption_key or not settings.encryption_key.get_secret_value().strip():
            raise RuntimeError("ENCRYPTION_KEY must be set in production")


settings = Settings()
