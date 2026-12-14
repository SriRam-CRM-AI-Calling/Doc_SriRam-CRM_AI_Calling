import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import HTTPException, Request, Response, status
from jwt import InvalidTokenError
from pwdlib import PasswordHash

from app.core.config import settings

ACCESS_COOKIE = "doccrm_access"
REFRESH_COOKIE = "doccrm_refresh"
CSRF_COOKIE = "doccrm_csrf"
ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=7)
_dev_key = secrets.token_urlsafe(48)
_passwords = PasswordHash.recommended()


def signing_key() -> str:
    if settings.jwt_secret is not None:
        key = settings.jwt_secret.get_secret_value()
        if len(key) < 32:
            raise RuntimeError("JWT_SECRET must be at least 32 characters")
        return key
    if settings.environment != "development":
        raise RuntimeError("JWT_SECRET is required outside development")
    return _dev_key


def hash_password(password: str) -> str:
    return _passwords.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _passwords.verify(password, password_hash)


DUMMY_HASH = hash_password(secrets.token_urlsafe(32))


def issue_token(user_id: str, clinic_id: str | None, kind: str, jti: str) -> str:
    now = datetime.now(UTC)
    expiry = now + (ACCESS_TTL if kind == "access" else REFRESH_TTL)
    return jwt.encode(
        {"sub": user_id, "clinic_id": clinic_id, "typ": kind, "jti": jti,
         "iat": now, "exp": expiry, "iss": "doccrm", "aud": "doccrm"},
        signing_key(),
        algorithm="HS256",
    )


def read_token(token: str | None, kind: str) -> dict:
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required")
    try:
        payload = jwt.decode(
            token, signing_key(), algorithms=["HS256"], issuer="doccrm", audience="doccrm",
            options={"require": ["sub", "typ", "jti", "exp", "iat", "iss", "aud"]},
        )
    except InvalidTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session") from exc
    if payload.get("typ") != kind or not isinstance(payload.get("sub"), str):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    return payload


def jti_digest(jti: str) -> str:
    return hashlib.sha256(jti.encode()).hexdigest()


def login_fingerprint(email: str) -> str:
    return hmac.new(signing_key().encode(), email.lower().encode(), hashlib.sha256).hexdigest()[:36]


def new_jti() -> str:
    return secrets.token_urlsafe(32)


def set_auth_cookies(response: Response, access: str, refresh: str) -> None:
    secure = settings.environment != "development"
    response.set_cookie(ACCESS_COOKIE, access, max_age=int(ACCESS_TTL.total_seconds()),
                        httponly=True, secure=secure, samesite="lax", path="/api")
    response.set_cookie(REFRESH_COOKIE, refresh, max_age=int(REFRESH_TTL.total_seconds()),
                        httponly=True, secure=secure, samesite="lax", path="/api/auth")
    response.set_cookie(CSRF_COOKIE, secrets.token_urlsafe(32),
                        max_age=int(REFRESH_TTL.total_seconds()), httponly=False,
                        secure=secure, samesite="lax", path="/")


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/api")
    response.delete_cookie(REFRESH_COOKIE, path="/api/auth")
    response.delete_cookie(CSRF_COOKIE, path="/")


def require_csrf(request: Request) -> None:
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get("X-CSRF-Token")
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF check failed")
