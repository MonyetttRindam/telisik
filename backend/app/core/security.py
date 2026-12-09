from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import get_settings

password_hasher = PasswordHash.recommended()
# Pre-computed dummy hash untuk menyamakan waktu komputasi saat email tidak ditemukan saat login
_DUMMY_PASSWORD_HASH = password_hasher.hash("telisik-constant-time-dummy-password")


def hash_password(plain_password: str) -> str:
    return password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    return password_hasher.verify(plain_password, password_hash)


def verify_dummy_password(plain_password: str) -> None:
    """Jalankan verifikasi dummy untuk meminimalkan timing side-channel pada login."""
    password_hasher.verify(plain_password, _DUMMY_PASSWORD_HASH)


def create_access_token(subject: str, extra_claims: dict[str, Any] | None = None) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    expire = now + timedelta(minutes=settings.jwt_expire_minutes)
    payload: dict[str, Any] = {
        "sub": subject,
        "typ": "access",
        "iat": now,
        "exp": expire,
    }
    if extra_claims:
        payload.update(extra_claims)

    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )
    token_type = payload.get("typ")
    if token_type is not None and token_type != "access":
        raise jwt.InvalidTokenError("Jenis token tidak valid untuk akses API.")
    return payload


def create_file_access_token(object_path: str, expires_in: int = 3600) -> str:
    """Buat signed token sementara yang terikat ke satu object_path lokal."""
    settings = get_settings()
    now = datetime.now(UTC)
    clean = object_path.lstrip("/").replace("\\", "/")
    payload: dict[str, Any] = {
        "typ": "local_file",
        "path": clean,
        "iat": now,
        "exp": now + timedelta(seconds=max(60, expires_in)),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def verify_file_access_token(token: str, expected_path: str) -> bool:
    """Verifikasi bahwa token signed valid dan cocok persis dengan path file yang diminta."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.PyJWTError:
        return False
    clean_expected = expected_path.lstrip("/").replace("\\", "/")
    return payload.get("typ") == "local_file" and payload.get("path") == clean_expected
