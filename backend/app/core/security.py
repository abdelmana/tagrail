"""
core/security.py — Password hashing, JWT token creation and validation.

Uses:
  - bcrypt            for password hashing
  - python-jose[cryptography]  for JWT (HS256)
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
from jose import JWTError, jwt

from ..config import get_settings

settings = get_settings()

# ── Password hashing ──────────────────────────────────────────────────────


def hash_password(plain: str) -> str:
    """Return a bcrypt hash of the plain-text password."""
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    """Return True if plain matches hashed."""
    return bcrypt.checkpw(plain.encode(), hashed.encode())


# ── JWT tokens ────────────────────────────────────────────────────────────

def _create_token(data: dict[str, Any], expires_delta: timedelta) -> str:
    payload = data.copy()
    payload["exp"] = datetime.now(timezone.utc) + expires_delta
    payload["iat"] = datetime.now(timezone.utc)
    payload["jti"] = secrets.token_urlsafe(16)
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_access_token(user_id: str, email: str, roles: list[str]) -> str:
    """
    Short-lived token included in Authorization: Bearer header.
    Contains: sub (user_id), email, roles, token_type=access.
    """
    return _create_token(
        {"sub": user_id, "email": email, "roles": roles, "token_type": "access"},
        timedelta(minutes=settings.access_token_expire_minutes),
    )


def create_refresh_token(user_id: str) -> str:
    """Long-lived token used to obtain new access tokens."""
    return _create_token(
        {"sub": user_id, "token_type": "refresh"},
        timedelta(days=settings.refresh_token_expire_days),
    )


def decode_token(token: str) -> dict[str, Any]:
    """
    Decode and validate a JWT token.
    Raises jose.JWTError on invalid/expired tokens.
    """
    return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])


# ── Secret encryption (Fernet for DB-stored secrets) ─────────────────────

def _get_fernet():
    """Return a Fernet instance (lazy import to avoid startup cost if unused)."""
    try:
        from cryptography.fernet import Fernet, InvalidToken  # noqa: F401
        key = settings.encryption_key.encode()
        # If the key looks like a raw hex string rather than a URL-safe base64 Fernet key,
        # generate a safe one from it deterministically.
        try:
            return Fernet(key)
        except Exception:
            import base64, hashlib
            derived = base64.urlsafe_b64encode(hashlib.sha256(key).digest())
            return Fernet(derived)
    except ImportError:
        raise RuntimeError("Install 'cryptography' to enable secret encryption.")


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a secret string for database storage."""
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a Fernet-encrypted secret from the database."""
    return _get_fernet().decrypt(ciphertext.encode()).decode()
