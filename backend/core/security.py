import base64
import hashlib
from datetime import timedelta
from typing import Any

import bcrypt
from jose import JWTError, jwt

from core.config import settings
from core.timezone import now_ist


def _normalize_password(password: str) -> bytes:
    raw = password.encode("utf-8")
    if len(raw) <= 72:
        return raw

    # bcrypt ignores bytes beyond 72. Pre-hash long inputs to preserve entropy.
    digest = hashlib.sha256(raw).digest()
    return base64.b64encode(digest)


def hash_password(password: str) -> str:
    normalized = _normalize_password(password)
    hashed = bcrypt.hashpw(normalized, bcrypt.gensalt(rounds=12))
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(_normalize_password(plain_password), hashed_password.encode("utf-8"))
    except ValueError:
        return False


def _create_token(subject: str, token_type: str, expires_delta: timedelta) -> str:
    now = now_ist()
    payload = {
        "sub": subject,
        "type": token_type,
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_access_token(subject: str) -> str:
    expires = timedelta(minutes=settings.access_token_expire_minutes)
    return _create_token(subject=subject, token_type="access", expires_delta=expires)


def create_refresh_token(subject: str) -> str:
    expires = timedelta(days=settings.refresh_token_expire_days)
    return _create_token(subject=subject, token_type="refresh", expires_delta=expires)


def decode_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
        raise ValueError("Invalid or expired token") from exc
