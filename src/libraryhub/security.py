"""Password hashing (scrypt, standard library only) and JWT access tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Callable

import jwt

ALGORITHM = "HS256"
SCRYPT_R, SCRYPT_P, _DKLEN = 8, 1, 32

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str, n: int) -> str:
    """Hash with a fresh 16-byte salt; the cost parameters live in the string so they can change later."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=SCRYPT_R, p=SCRYPT_P, dklen=_DKLEN)
    return f"scrypt${n}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = bytes.fromhex(digest_hex)
        digest = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except ValueError:
        return False
    return hmac.compare_digest(digest, expected)


class TokenError(Exception):
    """Raised for any token that must not be accepted (bad signature, malformed, expired)."""


def create_access_token(*, user_id: int, role: str, secret: str, now: datetime, minutes: int) -> str:
    issued = int(now.timestamp())
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": issued,
        "exp": issued + int(timedelta(minutes=minutes).total_seconds()),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def decode_access_token(token: str, *, secret: str, now: datetime) -> dict:
    """Verify signature with PyJWT but check expiry ourselves against the injected clock.

    PyJWT compares `exp` to the real wall clock, which would make expiry untestable
    and inconsistent with the rest of the app that runs on an injectable clock.
    """
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            options={"verify_exp": False, "verify_iat": False, "require": ["sub", "role", "iat", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError("invalid token") from exc
    if not isinstance(claims.get("exp"), int) or now.timestamp() >= claims["exp"]:
        raise TokenError("token expired")
    return claims
