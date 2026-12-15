from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.appointments import router as appointments_router
from app.api.auth import router as auth_router
from app.api.automations import router as automations_router
from app.api.billing import router as billing_router
from app.api.clinic import router as clinic_router
from app.api.clinic_setup import router as clinic_setup_router
from app.api.crm import router as crm_router
from app.api.health import router as health_router
from app.api.ingestion import router as ingestion_router
from app.api.owner import router as owner_router
from app.api.platform_config import router as platform_config_router
from app.api.public_v1 import router as public_v1_router
from app.api.queue import router as queue_router
from app.api.voice import router as voice_router
from app.api.whatsapp import router as whatsapp_router
from app.core.auth import signing_key
from app.core.config import settings, validate_production_secrets
from app.core.crypto import fernet_key
from app.core.rate_limit import rate_limit_middleware

if settings.sentry_dsn:
    try:
        import sentry_sdk

        sentry_sdk.init(dsn=settings.sentry_dsn, environment=settings.environment)
    except ImportError as exc:
        raise RuntimeError("SENTRY_DSN is set but sentry-sdk is not installed") from exc


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_production_secrets()
    signing_key()  # Fail startup if a hosted environment lacks a strong key.
    fernet_key()
    yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)
origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-API-Key"],
)


@app.middleware("http")
async def webhook_body_size_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith(("/api/hooks/", "/api/webhooks/", "/api/voicelink/")):
        content_len = request.headers.get("content-length")
        if content_len and content_len.isdigit() and int(content_len) > settings.max_webhook_body_bytes:
            return JSONResponse(
                {"detail": "Webhook payload too large"},
                status_code=status.HTTP_413_CONTENT_ENTITY_TOO_LARGE
                if hasattr(status, "HTTP_413_CONTENT_ENTITY_TOO_LARGE")
                else 413,
            )
    return await call_next(request)


app.middleware("http")(rate_limit_middleware)
app.include_router(health_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(owner_router, prefix="/api")
app.include_router(clinic_router, prefix="/api")
app.include_router(clinic_setup_router, prefix="/api")
app.include_router(crm_router, prefix="/api")
app.include_router(appointments_router, prefix="/api")
app.include_router(automations_router, prefix="/api")
app.include_router(billing_router, prefix="/api")
app.include_router(platform_config_router, prefix="/api")
app.include_router(public_v1_router, prefix="/api")
app.include_router(voice_router, prefix="/api")
app.include_router(queue_router, prefix="/api")
app.include_router(ingestion_router, prefix="/api")
app.include_router(whatsapp_router, prefix="/api")
