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
    public_base_url: str = Field(
        default="http://localhost:8001",
        validation_alias=AliasChoices("PUBLIC_BASE_URL", "API_BASE_URL"),
    )
    VOICELINK_ENV: str = "production"
    VOICELINK_CLIENT_ID: str = ""
    VOICELINK_API_TOKEN: str = ""
    VOICELINK_API_BASE_URL: str = ""
    VOICELINK_WEBSOCKET_URL: str = ""
    GOOGLE_CLOUD_PROJECT: str = ""
    GOOGLE_CLOUD_LOCATION: str = "asia-south1"
    GEMINI_MODEL: str = "gemini-live-2.5-flash-preview-native-audio"
    meta_graph_base_url: str = "https://graph.facebook.com/v21.0"
    meta_app_secret: SecretStr | None = None
    cors_origins: str = "http://localhost:5173,https://clinicapp.bsgdigitalmedia.com"
    trusted_proxy_ips: str = "127.0.0.1,::1"
    sentry_dsn: str = ""
    google_client_id: str = ""
    rate_limit_login_per_min: int = 30
    rate_limit_hooks_per_min: int = 120
    default_per_second_paise: int = 15
    default_whatsapp_paise: int = 100
    default_provider_cost_per_second_paise: int = 6
    max_webhook_body_bytes: int = 131_072


def validate_production_secrets() -> None:
    if settings.environment.lower() == "production":
        if not settings.jwt_secret or not settings.jwt_secret.get_secret_value().strip():
            raise RuntimeError("JWT_SECRET must be set in production")
        if not settings.encryption_key or not settings.encryption_key.get_secret_value().strip():
            raise RuntimeError("ENCRYPTION_KEY must be set in production")
        if "local-only-change-me" in settings.database_url.get_secret_value():
            raise RuntimeError("DATABASE_URL must not use default dev password in production")


settings = Settings()
