"""Runtime settings read from the environment.

Settings are a plain frozen dataclass so tests can build them directly instead of
patching environment variables.
"""

from __future__ import annotations

import os
import secrets
import warnings
from dataclasses import dataclass

MIN_SECRET_LENGTH = 16
DEFAULT_DATABASE_URL = "sqlite:///./libraryhub.db"
# 2**14 is the interactive-login cost recommended for scrypt; tests pass a lower value for speed.
DEFAULT_SCRYPT_N = 2**14


@dataclass(frozen=True)
class Settings:
    secret: str
    database_url: str = DEFAULT_DATABASE_URL
    token_minutes: int = 60
    scrypt_n: int = DEFAULT_SCRYPT_N

    def __post_init__(self) -> None:
        if len(self.secret) < MIN_SECRET_LENGTH:
            raise ValueError(f"LIBRARYHUB_SECRET must be at least {MIN_SECRET_LENGTH} characters")
        if self.token_minutes <= 0:
            raise ValueError("token lifetime must be positive")

    @classmethod
    def from_env(cls) -> "Settings":
        """Build settings from env vars; a missing secret gets a random one so the app still starts."""
        secret = os.environ.get("LIBRARYHUB_SECRET")
        if not secret:
            warnings.warn(
                "LIBRARYHUB_SECRET is not set; using a random secret, so tokens die on restart",
                RuntimeWarning,
                stacklevel=2,
            )
            secret = secrets.token_urlsafe(32)
        return cls(
            secret=secret,
            database_url=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
            token_minutes=int(os.environ.get("LIBRARYHUB_TOKEN_MINUTES", "60")),
        )
