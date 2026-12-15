import hashlib
import hmac
import re

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

# Stable dev-only Fernet key so local restarts can still decrypt dev DB records.
# Staging/production MUST set ENCRYPTION_KEY (checked below).
_DEV_FERNET_KEY = b"ZGV2LW9ubHktZG9jLWNybS1mZXJuZXQta2V5LTAwMDE="
_PHONE_CLEAN_RE = re.compile(r"[\s\-().]+")
_INDIAN_MOBILE_RE = re.compile(r"^[6-9]\d{9}$")


def fernet_key() -> bytes:
    if settings.encryption_key is not None and settings.encryption_key.get_secret_value().strip():
        raw = settings.encryption_key.get_secret_value().encode()
        Fernet(raw)  # Validate base64 32-byte Fernet key format.
        return raw
    if settings.environment.lower() != "development":
        raise RuntimeError("ENCRYPTION_KEY is required outside development")
    return _DEV_FERNET_KEY


def _fernet() -> Fernet:
    return Fernet(fernet_key())


def encrypt_text(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_text(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt protected field") from exc


def phone_lookup_hash(clinic_id: str, e164_phone: str) -> str:
    msg = f"{clinic_id}:{e164_phone}".encode()
    return hmac.new(fernet_key(), msg, hashlib.sha256).hexdigest()


def normalize_indian_phone(raw: str) -> str:
    cleaned = _PHONE_CLEAN_RE.sub("", (raw or "").strip())
    if cleaned.startswith("+91"):
        digits = cleaned[3:]
    elif cleaned.startswith("91") and len(cleaned) == 12:
        digits = cleaned[2:]
    elif cleaned.startswith("0") and len(cleaned) == 11:
        digits = cleaned[1:]
    else:
        digits = cleaned
    if not _INDIAN_MOBILE_RE.match(digits):
        raise ValueError("Invalid Indian mobile number")
    return f"+91{digits}"
